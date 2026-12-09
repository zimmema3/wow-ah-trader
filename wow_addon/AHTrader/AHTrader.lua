-- AH Trader core: data file access, analysis and auction house scanning.
-- The window lives in AHTrader_UI.lua; both share the addon namespace table `ns`.
--
-- After a full auction scan (ours or Auctionator's) it lists vendor snipes, buys below the
-- 7-day median and arbitrage between auction houses, and shows a materials overview with
-- medians, trends and price forecasts that the wow-ah-trader project computes on GitHub
-- (the game cannot reach the internet, so they arrive in AHTrader_Data.lua).
-- Read-only: it never buys anything, clicking a row only fills the search box.
-- Works with the modern auction house (C_AuctionHouse, WoW Forever / Mainline client)
-- and with the classic one (QueryAuctionItems getAll) - whichever the client has.
local ADDON, ns = ...
ns = ns or {}
local AHT = CreateFrame("Frame")
ns.AHT = AHT

ns.results = {}          -- opportunities from the last scan
ns.resultsSummary = false -- results come from a summary (browse) scan
ns.lastScan = nil        -- { items, house, summary, n, bad } of the last scan, for re-analysis
ns.scanPrice = {}        -- [itemID] = cheapest unit price seen in the last scan
local scanToken, waitingForScan = 0, false
ns.processing = false

local DEFAULTS = { popup = true }
-- Stranglethorn / Cape of STV, Tanaris, Winterspring (classic and modern uiMapIDs)
local NEUTRAL_MAPS = { [1434] = true, [1446] = true, [1452] = true, [224] = true, [210] = true, [71] = true, [83] = true }
local NEUTRAL_ZONES = { ["Booty Bay"] = true, ["Gadgetzan"] = true, ["Everlook"] = true,
                        ["Stranglethorn Vale"] = true, ["Tanaris"] = true, ["Winterspring"] = true }
ns.HOUSE_CZ = { alliance = "Aliance", horde = "Horda", blackwater = "Blackwater" }
-- material groups exported by the data file (D.mat[itemID] = key)
ns.GROUPS = {
  { "herb", "Byliny" }, { "cloth", "Latky" }, { "ore", "Rudy a kameny" }, { "ench", "Enchant" },
  { "elem", "Elementaly" }, { "leather", "Kuze" }, { "gem", "Perly a drahokamy" },
}
ns.GROUP_CZ = {}
for _, g in ipairs(ns.GROUPS) do ns.GROUP_CZ[g[1]] = g[2] end
local CHUNK = 1000 -- auctions processed per frame

local AH = C_AuctionHouse
local MODERN = AH and AH.ReplicateItems and AH.GetNumReplicateItems and true or false
ns.MODERN = MODERN
local GetInfo = (C_Item and C_Item.GetItemInfo) or GetItemInfo
ns.GetInfo = GetInfo

local function D() return AHTRADER_DATA end
ns.D = D

-- one accessor for both auction APIs: returns n, info(i), link(i)
local function auctionList()
  if MODERN then
    return AH.GetNumReplicateItems() or 0,
      function(i) return AH.GetReplicateItemInfo(i - 1) end,   -- modern API is 0-based
      function(i) return AH.GetReplicateItemLink(i - 1) end
  end
  return GetNumAuctionItems("list") or 0,
    function(i) return GetAuctionItemInfo("list", i) end,
    function(i) return GetAuctionItemLink("list", i) end
end

local function ahFrame() return (MODERN and AuctionHouseFrame) or AuctionFrame end
ns.ahFrame = ahFrame

local function say(msg) DEFAULT_CHAT_FRAME:AddMessage("|cfff47230AH Trader:|r " .. msg) end
ns.say = say

-- clients differ: WoW Forever has GetMoneyString but no global GetCoinTextureString
local function plainMoney(c)
  local g, s, k = math.floor(c / 10000), math.floor(c / 100) % 100, c % 100
  if g > 0 then return string.format("%dg %ds %dc", g, s, k) end
  if s > 0 then return string.format("%ds %dc", s, k) end
  return k .. "c"
end
local function money(c)
  if c == nil then return "" end
  c = math.floor(c + 0.5)
  local ok, s
  if GetMoneyString then
    ok, s = pcall(GetMoneyString, c, true)
  else
    local fmt = (C_CurrencyInfo and C_CurrencyInfo.GetCoinTextureString) or GetCoinTextureString
    if fmt then ok, s = pcall(fmt, c) end
  end
  if ok and type(s) == "string" then return s end
  return plainMoney(c)
end
ns.money = money

local function pct(x)
  if x == nil then return "" end
  return string.format("%+d %%", math.floor(x * 100 + (x >= 0 and 0.5 or -0.5)))
end
ns.pct = pct

-- the game hides Lua errors by default, so a failing click would look like "nothing happens"
local function safe(fn)
  return function(...)
    local ok, err = pcall(fn, ...)
    if not ok then say("|cffff4040chyba:|r " .. tostring(err)) end
  end
end
ns.safe = safe

-- UI hooks (filled in by AHTrader_UI.lua; harmless no-ops without it)
ns.ui = ns.ui or {}
local function uiCall(name, ...)
  local f = ns.ui[name]
  if f then return f(...) end
end

-- wall-clock seconds: survives /reload and relog, same clock Auctionator uses
local function now() return (time and time()) or 0 end
local SCAN_COOLDOWN = 15 * 60

-- when the last full scan happened (ours, saved across reloads, or Auctionator's)
local function lastScanAt()
  local t = (AHTraderDB and AHTraderDB.lastScan) or 0
  local a = AUCTIONATOR_SAVEDVARS and tonumber(AUCTIONATOR_SAVEDVARS.TimeOfLastReplicateScan) or 0
  if a > t then t = a end
  return t > 0 and t or nil
end

-- seconds until the server allows another full scan (0 = now)
local function scanWait()
  local last = lastScanAt()
  if not last then return 0 end
  local left = SCAN_COOLDOWN - (now() - last)
  return left > 0 and math.floor(left) or 0
end
ns.scanWait = scanWait

local function mmss(s) return string.format("%d:%02d", math.floor(s / 60), s % 60) end
ns.mmss = mmss

local function currentHouse()
  local map = C_Map and C_Map.GetBestMapForUnit and C_Map.GetBestMapForUnit("player")
  if (map and NEUTRAL_MAPS[map]) or NEUTRAL_ZONES[GetZoneText() or ""] or NEUTRAL_ZONES[GetSubZoneText() or ""] then
    return "blackwater"
  end
  return UnitFactionGroup("player") == "Horde" and "horde" or "alliance"
end
ns.currentHouse = currentHouse

local function cfg(key, default)
  local d = D()
  if d and d[key] ~= nil then return d[key] end
  return default
end
ns.cfg = cfg

-- ------------------------------------------------------------------ settings
-- every setting has a default from the data file (config.toml on GitHub) and can be
-- overridden in the Settings tab (stored in AHTraderDB.opt)
ns.SETTINGS = {
  { key = "snipeMin", label = "Min. zisk vendor snipu", kind = "money",
    steps = { 50, 100, 200, 500, 1000, 2000, 5000, 10000 }, default = function() return math.max(100, cfg("snipeMinProfit", 50)) end },
  { key = "minPerClick", label = "Min. zisk za 1 nakup (klik)", kind = "money",
    steps = { 1, 5, 10, 20, 50, 100, 200, 500 }, default = function() return 20 end },
  { key = "minProfit", label = "Min. zisk obchodu (cely scan)", kind = "money",
    steps = { 100, 500, 1000, 2000, 5000, 10000, 20000, 50000, 100000 }, default = function() return cfg("minProfit", 2000) end },
  { key = "minProfitPiece", label = "Min. zisk za 1 ks (souhrnny scan)", kind = "money",
    steps = { 100, 200, 500, 1000, 2000, 5000, 10000 }, default = function() return 100 end },
  { key = "minRoi", label = "Min. navratnost", kind = "pct",
    steps = { 0.05, 0.10, 0.15, 0.20, 0.30, 0.50, 1.0 }, default = function() return cfg("minRoi", 0.10) end },
  { key = "dealThreshold", label = "Pod trhem = cena pod", kind = "pct0",
    steps = { 0.5, 0.6, 0.7, 0.75, 0.8, 0.85, 0.9 }, default = function() return cfg("dealThreshold", 0.75) end },
  { key = "minDailySold", label = "Min. prodej za den (ks)", kind = "num",
    steps = { 1, 2, 3, 5, 10, 20, 50 }, default = function() return cfg("minDailySold", 5) end },
  { key = "maxSupplyDays", label = "Max. zasoba na trhu (dny)", kind = "num",
    steps = { 1, 2, 3, 5, 7, 14 }, default = function() return 3 end },
  { key = "signal", label = "Signal koupit/prodat od", kind = "pct",
    steps = { 0.05, 0.10, 0.15, 0.20, 0.30 }, default = function() return 0.15 end },
}
ns.SETTING = {}
for _, s in ipairs(ns.SETTINGS) do ns.SETTING[s.key] = s end

local function opt(key)
  local o = AHTraderDB and AHTraderDB.opt
  if o and o[key] ~= nil then return o[key] end
  local s = ns.SETTING[key]
  return s and s.default() or nil
end
ns.opt = opt

-- houses the arbitrage may sell to (all from the data file unless switched off in Settings)
local function arbEnabled(house)
  return not (AHTraderDB and AHTraderDB.arbOff and AHTraderDB.arbOff[house])
end
ns.arbEnabled = arbEnabled

-- arbitrage routes from the data file (config.toml arb_routes), e.g. only Blackwater -> Alliance;
-- an older data file without routes allows every route
local function arbRoute(buy, sell)
  local d = D()
  if not (d and d.routes) then return true end
  return d.routes[buy .. ">" .. sell] == true
end
ns.arbRoute = arbRoute

-- can anything be bought somewhere and sold on this house?
function ns.arbTarget(sell)
  for _, h in ipairs((D() and D().houses) or { "alliance", "blackwater" }) do
    if h ~= sell and arbRoute(h, sell) then return true end
  end
  return false
end

local function houses()
  local d = D()
  return (d and d.houses) or { "alliance", "blackwater" }
end
ns.houses = houses

local function cutOf(house)
  local d = D()
  if d and d.cut and d.cut[house] then return d.cut[house] end
  return house == "blackwater" and 0.15 or 0.05
end
ns.cutOf = cutOf

local function vendorPrice(id)
  local d = D()
  if d and d.vendor and d.vendor[id] then return d.vendor[id] end
  local p = select(11, GetInfo(id))
  return p or 0
end
ns.vendorPrice = vendorPrice

-- h row of the data file = {7-day median, sold per day, cheapest now, listed now, 7-day minimum, 24 h trend}
local function hist(house, id)
  local d = D()
  return d and d.h and d.h[house] and d.h[house][id]
end
ns.hist = hist

-- deposit per piece for one listing = vendor price x rate (same as the dashboard, config [fees])
local DEPOSIT_RATE = { alliance = 0.15, horde = 0.15, blackwater = 0.75 }
local function depositOf(id, house)
  local d = D()
  local rate = (d and d.deposit and d.deposit[house]) or DEPOSIT_RATE[house] or 0.15
  if rate <= 0 then return 0 end
  return math.max(1, vendorPrice(id) * rate)
end
ns.depositOf = depositOf

-- chance that a cheapest listing sells (same formula as the dashboard): turnover x 2, 10-95 %
local function sellChance(daily, listed)
  if not daily then return 0.5 end
  if not listed or listed <= 0 then return daily > 0 and 0.95 or 0.1 end
  return math.max(0.1, math.min(0.95, 2 * daily / listed))
end

-- weapons and armour: one-off pieces whose "sold per day" estimate is unreliable
-- (an expired auction looks like a sale), so they are left out of median/arbitrage deals
local GEAR_CLASS = { [2] = true, [4] = true }
local function isGear(id)
  local instant = (C_Item and C_Item.GetItemInfoInstant) or GetItemInfoInstant
  if not instant then return false end
  local ok, _, _, _, _, _, classID = pcall(instant, id)
  return ok and GEAR_CLASS[classID] or false
end

local function groupOf(id)
  local d = D()
  return d and d.mat and d.mat[id]
end
ns.groupOf = groupOf

local function itemName(id)
  local name = GetInfo(id)
  if name then return name end
  local d = D()
  return (d and d.names and d.names[id]) or ("item " .. id)
end
ns.itemName = itemName

-- ------------------------------------------------------------------ analysis

-- buy lots (sorted by unit price) while unit < maxUnit, at most capQty pieces;
-- every lot is one purchase (one click), so lots earning less than minClick are skipped
local function takeLots(lots, maxUnit, capQty, netUnit, minClick)
  local qty, cost, profit, clicks = 0, 0, 0, 0
  for _, l in ipairs(lots) do
    if l.unit >= maxUnit or qty >= capQty then break end
    local p = l.count * netUnit - l.buyout
    if p >= (minClick or 0) then
      qty, cost, profit, clicks = qty + l.count, cost + l.buyout, profit + p, clicks + 1
    end
  end
  return qty, cost, profit, clicks
end

local KIND_ORDER = { Vendor = 1 }

-- summary = data from a browse (summary) scan: per item only the lowest price is known,
-- so every item is one 1-piece lot and the profit is per piece (a lower bound)
local function analyze(items, house, summary)
  local d = D()
  local out = {}
  local und = cfg("undercut", 0.01)
  local minRoi = opt("minRoi")
  local minProfit = summary and opt("minProfitPiece") or opt("minProfit")
  minProfit = math.max(minProfit, 100) -- nothing under 1s is shown
  local minSold, maxDays = opt("minDailySold"), opt("maxSupplyDays")
  local snipeMin = math.max(opt("snipeMin"), 1)
  -- summary scans know one price per item (one lot), so the per-click limit is the per-piece one
  local minClick = summary and 0 or opt("minPerClick")
  local exclude, suspect = (d and d.exclude) or {}, (d and d.suspect) or {}
  local allHouses = houses()
  local function liquid(h)
    return h and h[1] > 0 and h[2] >= minSold and (h[4] or 0) <= h[2] * maxDays
  end

  local failed, firstErr = 0, nil
  for id, it in pairs(items) do
   -- one broken item (e.g. unknown to the client) must not stop the whole analysis,
   -- but the failures are counted and reported (a silent skip once hid a real bug)
   local okItem, errItem = pcall(function()
    table.sort(it.lots, function(a, b) return a.unit < b.unit end)
    -- all offers known (opened in the AH): count clicks like a full scan
    local minClick = (it.depth and opt("minPerClick")) or minClick
    -- unit prices on every house: here = this scan, elsewhere = cheapest now from the data file
    local prices = { [house] = it.lots[1] and it.lots[1].unit }
    for _, hs in ipairs(allHouses) do
      local o = hs ~= house and hist(hs, id)
      if o and o[3] and o[3] > 0 then prices[hs] = o[3] end
    end
    local function add(row)
      row.id, row.name, row.link, row.prices, row.group = id, it.name, it.link, prices, groupOf(id)
      out[#out + 1] = row
    end

    -- 1) vendor snipe: whole stacks cheaper than what an NPC pays
    local v = vendorPrice(id)
    if v > 0 and not exclude[id] and not suspect[house .. ":" .. id] then
      local qty, cost, profit, clicks = 0, 0, 0, 0
      for _, l in ipairs(it.lots) do
        local p = v * l.count - l.buyout
        if p > 0 and p >= minClick then
          qty, cost, profit, clicks = qty + l.count, cost + l.buyout, profit + p, clicks + 1
        end
      end
      if profit >= snipeMin then
        add({ kind = "Vendor", qty = qty, cost = cost, profit = profit, sell = v, sellAt = "NPC", clicks = clicks, maxUnit = v - 1,
              note = "NPC vykoupi za " .. money(v) .. " / ks" })
      end
    end

    -- deals that rely on reselling need a market that really buys: no gear, enough turnover
    local tradable = AHTraderDB.gear or not isGear(id)

    -- 2) below the 7-day median of this house
    local h = hist(house, id)
    if tradable and liquid(h) then
      local sell = h[1] * (1 - und)
      local dep = depositOf(id, house)
      local net = sell * (1 - cutOf(house)) - dep * (1 - sellChance(h[2], h[4]))
      local qty, cost, profit, clicks = takeLots(it.lots, opt("dealThreshold") * h[1], math.max(1, h[2] * 3), net, minClick)
      if qty > 0 and profit >= minProfit and cost > 0 and profit / cost >= minRoi then
        add({ kind = "Pod trhem", qty = qty, cost = cost, profit = profit, sell = sell, sellAt = house, daily = h[2], med = h[1],
              maxUnit = opt("dealThreshold") * h[1],
              clicks = clicks,
              note = string.format("median %s, cut %d %%, deposit %s / ks", money(h[1]),
                                   math.floor(cutOf(house) * 100 + 0.5), money(dep)) })
      end
    end

    -- 3) arbitrage: buy here, sell on another house from the data file
    if tradable and d and d.h then
      for _, other in ipairs(allHouses) do
        local o = other ~= house and arbRoute(house, other) and arbEnabled(other) and hist(other, id)
        if liquid(o) then
          -- sell at the lower of the 7-day median and today's cheapest offer there
          local ref = o[1]
          if o[3] > 0 and o[3] < ref then ref = o[3] end
          local sell = ref * (1 - und)
          local transfer = 0
          if (house == "horde" and other == "alliance") or (house == "alliance" and other == "horde") then
            transfer = sell * cutOf("blackwater")
          end
          local dep = depositOf(id, other)
          local net = sell * (1 - cutOf(other)) - transfer - dep * (1 - sellChance(o[2], o[4]))
          local qty, cost, profit, clicks = takeLots(it.lots, net, math.max(1, o[2] * 3), net, minClick)
          if qty > 0 and profit >= minProfit and cost > 0 and profit / cost >= minRoi then
            add({ kind = "-> " .. ns.HOUSE_CZ[other], arb = true, qty = qty, cost = cost, profit = profit,
                  sell = sell, sellAt = other, daily = o[2], med = o[1], clicks = clicks, maxUnit = net,
                  note = string.format("%s: median %s, ted od %s, vystaveno %d; cut %d %%, deposit %s / ks",
                                       ns.HOUSE_CZ[other], money(o[1]), money(o[3]), o[4] or 0,
                                       math.floor(cutOf(other) * 100 + 0.5), money(dep)) })
          end
        end
      end
    end
   end)
   if not okItem then
     failed = failed + 1
     firstErr = firstErr or errItem
   end
  end
  for _, r in ipairs(out) do r.listed, r.depth = items[r.id].listed, items[r.id].depth end
  -- vendor snipes first (sure profit), then the rest; each group by profit
  table.sort(out, function(a, b)
    local ka, kb = KIND_ORDER[a.kind] or 2, KIND_ORDER[b.kind] or 2
    if ka ~= kb then return ka < kb end
    return a.profit > b.profit
  end)
  return out, failed, firstErr
end
ns.analyze = analyze

-- re-run the analysis of the last scan (after a settings change)
function ns.reanalyze()
  local s = ns.lastScan
  if not s then return end
  ns.results = analyze(s.items, s.house, s.summary)
  uiCall("refresh")
end

-- ------------------------------------------------------------------ materials overview

-- one row per material of the data file for the given house; group = key or "all"
function ns.materials(house, group)
  local d = D()
  local out = {}
  if not (d and d.mat) then return out end
  local pred = d.pred and d.pred[house]
  local edge = opt("signal")
  for id, g in pairs(d.mat) do
    if group == "all" or group == g then
      local h = hist(house, id)
      local here = ns.scanPrice[id] or (h and h[3] and h[3] > 0 and h[3]) or nil
      local med = h and h[1] > 0 and h[1] or nil
      local dev = (here and med) and (here / med - 1) or nil
      local p = pred and pred[id]
      local change = p and p[2] or nil
      local prices = {}
      for _, hs in ipairs(houses()) do
        local o = hist(hs, id)
        prices[hs] = (hs == house and here) or (o and o[3] and o[3] > 0 and o[3]) or nil
      end
      -- cheap vs. the median and/or expected to rise -> buy; the opposite -> sell
      local score = -(dev or 0) + (change or 0)
      local signal = nil
      if here and (med or change) then
        if score >= edge then signal = "KOUPIT" elseif score <= -edge then signal = "PRODAT" end
      end
      out[#out + 1] = {
        id = id, name = itemName(id), group = g, here = here, med = med, dev = dev,
        trend = h and h[6], change = change, predPrice = p and p[1], daily = h and h[2],
        listed = h and h[4], prices = prices, signal = signal, score = score,
      }
    end
  end
  return out
end

-- everything known about one item, for the detail panel
function ns.detail(id, house)
  local d = D()
  local lines = {}
  local function add(s) lines[#lines + 1] = s end
  local g = groupOf(id)
  if g then add("|cffaaaaaa" .. (ns.GROUP_CZ[g] or g) .. "|r") end
  local v = vendorPrice(id)
  if v > 0 then add("NPC vykoupi za " .. money(v)) end
  if ns.scanPrice[id] then add("Posledni scan (" .. ns.HOUSE_CZ[house] .. "): od " .. money(ns.scanPrice[id])) end
  for _, hs in ipairs(houses()) do
    local h = hist(hs, id)
    add(" ")
    add("|cffffd100" .. ns.HOUSE_CZ[hs] .. (hs == house and " (tady)" or "") .. "|r")
    if h then
      add("  ted od " .. (h[3] > 0 and money(h[3]) or "-") .. ", vystaveno " .. (h[4] or 0))
      add("  median 7 dni " .. money(h[1]) .. (h[5] and h[5] > 0 and (", min " .. money(h[5])) or ""))
      add(string.format("  prodej ~%.0f ks/den", h[2] or 0) .. (h[6] and (", 24 h " .. pct(h[6])) or ""))
      local p = d and d.pred and d.pred[hs] and d.pred[hs][id]
      if p then
        local weak = d.predInfo and d.predInfo.status ~= "ok"
        add("  predikce 24 h: " .. money(p[1]) .. " (" .. pct(p[2]) .. ")" .. (weak and " |cffaaaaaa(slaby model)|r" or ""))
      end
      local b = d and d.best and d.best[hs] and d.best[hs][id]
      if b then
        local DOW = { [0] = "po", "ut", "st", "ct", "pa", "so", "ne" }
        local s = string.format("  nejlevneji v %d h, nejdraz v %d h", b[1], b[2])
        if b[3] and b[3] >= 0 then s = s .. string.format(" (%s / %s)", DOW[b[3]] or "?", DOW[b[4]] or "?") end
        add(s)
      end
    else
      add("  zadna data")
    end
  end
  return table.concat(lines, "\n")
end

local function dataInfo()
  local d = D()
  if not d then return "bez dat z webu - jen vendor snipy" end
  return "data z webu: " .. (d.ts or "?"):sub(1, 16):gsub("T", " ") .. " UTC"
end
ns.dataInfo = dataInfo

-- ------------------------------------------------------------------ scanning

local function setStatus(text) uiCall("status", text) end
ns.setStatus = setStatus

local function finishScan(items, house, n, bad, summary)
  ns.lastScan = { items = items, house = house, summary = summary, n = n, bad = bad }
  ns.scanPrice = {}
  for id, it in pairs(items) do
    if it.lots[1] then
      local m = it.lots[1].unit
      for _, l in ipairs(it.lots) do if l.unit < m then m = l.unit end end
      ns.scanPrice[id] = m
    end
  end
  local results, failed, firstErr = analyze(items, house, summary)
  ns.results, ns.resultsSummary = results, summary
  ns.processing = false
  local what = summary and "souhrnny scan %d itemu" or "scan %d aukci"
  say(string.format(what .. ": %d prilezitosti (%s).", n, #results, dataInfo())
      .. (bad > 0 and (" Preskoceno vadnych: " .. bad) or ""))
  if failed > 0 then
    say(string.format("|cffff4040%d itemu se nepodarilo vyhodnotit|r, prvni chyba: %s", failed, tostring(firstErr)))
  end
  if AHTraderDB.popup and #results > 0 then
    uiCall("show", house, "opp")
    PlaySound(SOUNDKIT and SOUNDKIT.AUCTION_WINDOW_OPEN or 5274)
  elseif uiCall("isShown") then
    uiCall("show", house)
  end
end

-- browse (summary) results of a search over the whole auction house - this is what
-- Auctionator's default full scan on WoW Forever produces (no 15-minute limit)
local function fullBrowseResults()
  if not (MODERN and AH.GetBrowseResults and AH.HasFullBrowseResults) then return nil end
  if not AH.HasFullBrowseResults() then return nil end
  local res = AH.GetBrowseResults()
  if res and #res > 200 then return res end
  return nil
end

function AHT:ProcessBrowse()
  local res = fullBrowseResults()
  if ns.processing or not res then return false end
  ns.processing = true
  local ok, err = pcall(function()
    local house = currentHouse()
    local items, bad = {}, 0
    for _, r in ipairs(res) do
      local good = pcall(function()
        local id = r.itemKey and r.itemKey.itemID
        local price, qty = r.minPrice, r.totalQuantity
        if id and price and price > 0 and qty and qty > 0 then
          local name, link = GetInfo(id)
          local it = items[id]
          if not it then
            it = { name = name, link = link, lots = {}, listed = 0 }
            items[id] = it
          end
          it.listed = it.listed + qty
          -- several rows for one item (e.g. different item levels): keep the cheapest
          if not it.lots[1] or price < it.lots[1].unit then
            it.lots[1] = { unit = price, count = 1, buyout = price }
          end
        end
      end)
      if not good then bad = bad + 1 end
    end
    finishScan(items, house, #res, bad, true)
  end)
  if not ok then
    ns.processing = false
    say("|cffff4040chyba pri zpracovani:|r " .. tostring(err))
  end
  return true
end

function AHT:Process()
  local n, info, link = auctionList()
  if ns.processing or n == 0 then return end
  ns.processing = true
  waitingForScan = false
  local house = currentHouse()
  local items, i, bad = {}, 1, 0
  setStatus("Zpracovavam " .. n .. " aukci...")
  -- one auction; the client sometimes returns broken rows (unknown item) - those are skipped
  local function read(k)
    local name, _, count, _, _, _, _, _, _, buyout, _, _, _, _, _, _, id = info(k)
    if id and buyout and buyout > 0 and count and count > 0 then
      local it = items[id]
      if not it then
        it = { name = name, link = link(k), lots = {} }
        items[id] = it
      end
      it.lots[#it.lots + 1] = { unit = buyout / count, count = count, buyout = buyout }
    end
  end
  local step
  step = function()
    -- never leave "processing" stuck: an error inside a timer would otherwise be silent
    local ok, err = pcall(function()
      local last = math.min(n, i + CHUNK - 1)
      for k = i, last do
        if not pcall(read, k) then bad = bad + 1 end
      end
      i = last + 1
      if i <= n then
        setStatus(string.format("Zpracovavam %d / %d aukci...", i - 1, n))
        C_Timer.After(0, step)
      else
        finishScan(items, house, n, bad, false)
      end
    end)
    if not ok then
      ns.processing = false
      say("|cffff4040chyba pri zpracovani:|r " .. tostring(err))
      setStatus(dataInfo())
    end
  end
  step()
end

function AHT:FullScan()
  local f = ahFrame()
  if not (f and f:IsShown()) then return say("Nejdriv otevri aukci.") end
  if ns.processing then return say("Porad zpracovavam predchozi scan...") end
  if MODERN then
    -- the server silently ignores a full scan within 15 minutes of the previous one,
    -- so reuse the data the client already has from it
    local left = scanWait()
    if left > 0 then
      if (AH.GetNumReplicateItems() or 0) > 200 then
        say("Dalsi cely scan jde za " .. mmss(left) .. ". Zatim ukazuju posledni scan.")
        AHT:Process()
      elseif fullBrowseResults() then
        say("Dalsi cely scan jde za " .. mmss(left) .. ". Zatim ukazuju souhrnny scan z Auctionatoru.")
        uiCall("show", currentHouse())
        AHT:ProcessBrowse()
      else
        say("Dalsi cely scan jde za " .. mmss(left) .. " (limit serveru). Mezitim pouzij Rychly scan - ten limit nema.")
        uiCall("show", currentHouse())
        setStatus("Dalsi scan za " .. mmss(left))
      end
      return
    end
    say("Spoustim cely scan aukce, server posle data za par sekund...")
    setStatus("Cekam na data ze serveru...")
    waitingForScan = true
    AH.ReplicateItems()
    C_Timer.After(45, function()
      if not waitingForScan then return end
      waitingForScan = false
      if (AH.GetNumReplicateItems() or 0) > 200 then
        AHT:Process()
      else
        -- the server ignored the request, so a scan we did not see must have run recently
        -- (e.g. before a /reload of an older version); be safe and assume a full cooldown
        AHTraderDB.lastScan = now()
        say("Server neposlal data - plati limit 15 minut od posledniho celeho scanu. Zkus to za "
            .. mmss(SCAN_COOLDOWN) .. ", nebo mezitim pouzij Rychly scan.")
        setStatus(dataInfo())
      end
    end)
  else
    local _, canAll = CanSendAuctionQuery()
    if not canAll then return say("Cely scan jde jen jednou za 15 minut - zkus to za chvili.") end
    say("Spoustim cely scan aukce (jde jen jednou za 15 minut)...")
    setStatus("Cekam na data ze serveru...")
    QueryAuctionItems("", nil, nil, 0, nil, nil, true, false, nil)
  end
end

-- quick scan = the same summary scan Auctionator does on WoW Forever: an empty browse query,
-- then keep asking for more pages (whenever the AH message throttle allows) until it is complete
local quick -- nil, or state of the running quick scan

local function browseCount()
  local res = AH.GetBrowseResults and AH.GetBrowseResults()
  return res and #res or 0
end

-- automatic processing: the same scan (kind + size) only once per 15 min; the buttons always process
local autoSeen = {}
local function seenScan(kind, n)
  local s = autoSeen[kind]
  if s and s.n == n and now() - s.t < 900 then return true end
  autoSeen[kind] = { n = n, t = now() }
  return false
end

local function throttleReady()
  return not AH.IsThrottledMessageSystemReady or AH.IsThrottledMessageSystemReady()
end

local function quickStep()
  if not quick then return end
  if AH.HasFullBrowseResults() then
    local wantDeep = quick.deep
    quick = nil
    seenScan("browse", browseCount()) -- later repeats of these results are not processed again
    if AHT:ProcessBrowse() then
      if wantDeep then ns.startDeep() end
    else
      say("Rychly scan dobehl, ale vratil malo itemu (" .. browseCount() .. ").")
      setStatus(dataInfo())
    end
    return
  end
  setStatus("Rychly scan: " .. browseCount() .. " itemu...")
  if not throttleReady() then quick.pending = "more"; return end
  quick.pending = nil
  AH.RequestMoreBrowseResults()
end

local function quickSend()
  if not throttleReady() then quick.pending = "send"; return end
  quick.pending = nil
  AH.SendBrowseQuery({ searchString = "", sorts = {}, filters = {}, itemClassFilters = {} })
end

function AHT:QuickScan(withOffers)
  local f = ahFrame()
  if not (f and f:IsShown()) then return say("Nejdriv otevri aukci.") end
  if not (MODERN and AH.SendBrowseQuery and AH.HasFullBrowseResults) then
    return say("Rychly scan na tomhle klientu nejde - pouzij Scan vse.")
  end
  if ns.processing or quick then return say("Scan uz bezi...") end
  if ns.stopDeep then ns.stopDeep() end
  quick = { deep = withOffers }
  say(withOffers and "Scan vse: souhrn cele aukce (asi minuta), pak nactu vsechny nabidky u nejlepsich prilezitosti..."
      or "Rychly scan cele aukce (jako v Auctionatoru), trva asi minutu...")
  setStatus("Rychly scan: zacinam...")
  quickSend()
end

function AHT:FromAuctionator()
  if not AHT:ProcessBrowse() then say("Neni co vyhodnotit - nejdriv udelej scan v Auctionatoru (nebo Rychly scan).") end
end

-- search the auction house for an item (fills the search box, never buys)
local pendingSearch -- {id, tries}: a search waiting for the AH throttle or for the item name

local function runSearch()
  local p = pendingSearch
  if not p then return end
  local f = ahFrame()
  if not (f and f:IsShown()) then pendingSearch = nil; return say("Nejdriv otevri aukci.") end
  if quick then pendingSearch = nil; return say("Bezi rychly scan - vyhledavani az po nem.") end
  -- the client name (exact, localized); the exported name only if the client does not know the item yet
  local name = GetInfo(p.id)
  if not name and p.tries < 4 then
    p.tries = p.tries + 1
    if C_Item and C_Item.RequestLoadItemDataByID then pcall(C_Item.RequestLoadItemDataByID, p.id) end
    C_Timer.After(0.3, function() if pendingSearch == p then runSearch() end end)
    return
  end
  name = name or itemName(p.id)
  -- the server drops queries sent while the AH throttle is busy: wait for the ready event
  if not throttleReady() then
    setStatus("Hledam " .. name .. " (cekam na server)...")
    C_Timer.After(1.5, function() if pendingSearch == p then runSearch() end end) -- in case the event never comes
    return
  end
  pendingSearch = nil
  local bar = AuctionHouseFrame and AuctionHouseFrame.SearchBar
  local ok, err = pcall(function()
    -- the Buy tab via its button, so addons that add own tabs (Auctionator) switch back too
    if AuctionHouseFrameBuyTab and AuctionHouseFrameBuyTab:IsShown() then AuctionHouseFrameBuyTab:Click()
    elseif AuctionHouseFrame.SetDisplayMode and AuctionHouseFrameDisplayMode then
      AuctionHouseFrame:SetDisplayMode(AuctionHouseFrameDisplayMode.Buy)
    end
    bar.SearchBox:SetText(name)
    bar:StartSearch()
  end)
  -- the buy key needs the item's offers: load them right after the search
  if ok and ns.buy then C_Timer.After(1, function() ns.buy.prefetch(p.id) end) end
  if ok then setStatus("Hledam v aukci: " .. name)
  else say("Hledej rucne: " .. name .. " (" .. tostring(err) .. ")") end
end

function ns.searchFor(id, name)
  if not id then return end
  if MODERN then
    pendingSearch = { id = id, tries = 0 }
    return runSearch()
  end
  name = GetInfo(id) or ((name and not name:match("^item %d")) and name) or itemName(id)
  if AuctionFrameTab1 and AuctionFrameTab_OnClick then AuctionFrameTab_OnClick(AuctionFrameTab1) end
  if BrowseName and AuctionFrameBrowse_Search then
    BrowseName:SetText(name)
    AuctionFrameBrowse_Search()
  else
    say("Hledej: " .. name)
  end
end

-- market depth: a summary scan knows only the cheapest price per item. When the item is opened in the
-- AH (our click or yours), the client gets every offer for it; those replace the 1-piece guess, so the
-- row shows how much is worth buying in total and what it earns against the median.
local depthToken = 0
local function readDepth(id, itemKey)
  local lots = {}
  if itemKey == nil and AH.GetNumCommoditySearchResults then
    for i = 1, AH.GetNumCommoditySearchResults(id) or 0 do
      local r = AH.GetCommoditySearchResultInfo(id, i)
      if r and r.unitPrice and r.unitPrice > 0 and (r.quantity or 0) > 0 then
        lots[#lots + 1] = { unit = r.unitPrice, count = r.quantity, buyout = r.unitPrice * r.quantity }
      end
    end
  elseif itemKey and AH.GetNumItemSearchResults then
    for i = 1, AH.GetNumItemSearchResults(itemKey) or 0 do
      local r = AH.GetItemSearchResultInfo(itemKey, i)
      local q = r and (r.quantity or 1) or 0
      if r and r.buyoutAmount and r.buyoutAmount > 0 and q > 0 then
        lots[#lots + 1] = { unit = r.buyoutAmount / q, count = q, buyout = r.buyoutAmount }
      end
    end
  end
  return lots
end

ns.itemKeys = {} -- itemID -> the exact itemKey of the last item search (needed to buy non-commodities)

function ns.applyDepth(id, itemKey)
  if itemKey then ns.itemKeys[id] = itemKey end
  if ns.buy then ns.buy.onResults(id) end
  -- a watched item is searched every few seconds: do not re-run the whole analysis each time
  if ns.buy and ns.buy.watching(id) then return end
  local s = ns.lastScan
  local it = s and s.summary and s.items and s.items[id]
  if not it then return end
  local lots = readDepth(id, itemKey)
  if #lots == 0 then return end
  local listed = 0
  for _, l in ipairs(lots) do listed = listed + l.count end
  it.lots, it.listed, it.depth = lots, math.max(it.listed or 0, listed), true
  if not ns.scanPrice then ns.scanPrice = {} end
  table.sort(lots, function(a, b) return a.unit < b.unit end)
  ns.scanPrice[id] = lots[1].unit
  -- results come in pages: re-evaluate once they stop arriving
  depthToken = depthToken + 1
  local token = depthToken
  C_Timer.After(0.5, function()
    if token ~= depthToken then return end
    ns.reanalyze()
    setStatus("Nabidky " .. itemName(id) .. ": " .. #lots .. " aukci, " .. listed .. " ks - zisk prepocitan na vsechny")
  end)
end

-- "Scan vse": after the summary scan, load every offer of the best opportunities one by one
-- (a read-only item search, the same Auctionator does for shopping lists), so their totals are exact.
-- The real full scan (ReplicateItems) gets no answer from the WoW Forever servers.
local DEEP_MAX = 40
local deep -- nil, or { queue, i, cur, token, wait }

function ns.stopDeep() deep = nil end

local function deepNext()
  if not deep then return end
  if deep.i > #deep.queue then
    local n = #deep.queue
    deep = nil
    say("Nabidky nactene u " .. n .. " nejlepsich prilezitosti - Zisk celkem je spocitany ze vsech nabidek.")
    setStatus(dataInfo())
    return
  end
  if pendingSearch or not throttleReady() then
    -- your own click goes first; continue when the AH is free again (event or this fallback)
    deep.wait = true
    deep.token = (deep.token or 0) + 1
    local token = deep.token
    C_Timer.After(1.5, function() if deep and deep.token == token then deepNext() end end)
    return
  end
  deep.wait = nil
  local id = deep.queue[deep.i]
  deep.i, deep.cur = deep.i + 1, id
  setStatus(string.format("Nacitam nabidky %d / %d: %s", deep.i - 1, #deep.queue, itemName(id)))
  local sortPrice = (Enum and Enum.AuctionHouseSortOrder and Enum.AuctionHouseSortOrder.Price) or 0
  local ok = pcall(AH.SendSearchQuery, AH.MakeItemKey(id), { { sortOrder = sortPrice, reverseSort = false } }, true)
  deep.token = (deep.token or 0) + 1
  local token = deep.token
  -- go on when the results arrive (see the events), or after a timeout when none come
  C_Timer.After(ok and 4 or 0, function() if deep and deep.token == token then deepNext() end end)
end

-- the item's offers arrived: continue with the next one shortly (results come in pages)
local function deepGot(id)
  if not (deep and deep.cur == id) then return end
  deep.cur = nil
  deep.token = (deep.token or 0) + 1
  local token = deep.token
  C_Timer.After(0.3, function() if deep and deep.token == token then deepNext() end end)
end

function ns.startDeep()
  if not (MODERN and AH.SendSearchQuery and AH.MakeItemKey) then return end
  local queue, seen = {}, {}
  for _, r in ipairs(ns.results) do
    if #queue >= DEEP_MAX then break end
    if not seen[r.id] and not r.depth then seen[r.id] = true; queue[#queue + 1] = r.id end
  end
  if #queue == 0 then return end
  deep = { queue = queue, i = 1 }
  deepNext()
end

local function toggleWindow()
  if uiCall("isShown") then return uiCall("hide") end
  -- no results yet but the client still holds a full scan (e.g. Auctionator's): use it
  if #ns.results == 0 and MODERN and (AH.GetNumReplicateItems() or 0) > 200 then
    uiCall("show", currentHouse())
    return AHT:Process()
  end
  uiCall("show", currentHouse())
  if #ns.results == 0 then AHT:ProcessBrowse() end
end
ns.toggleWindow = toggleWindow

AHT:SetScript("OnEvent", function(self, event, arg1)
  if event == "ADDON_LOADED" and arg1 == ADDON then
    AHTraderDB = AHTraderDB or {}
    for k, v in pairs(DEFAULTS) do if AHTraderDB[k] == nil then AHTraderDB[k] = v end end
    AHTraderDB.opt = AHTraderDB.opt or {}
    -- older versions kept the snipe minimum at the top level
    if AHTraderDB.snipeMin then AHTraderDB.opt.snipeMin = AHTraderDB.snipeMin; AHTraderDB.snipeMin = nil end
    AHTraderDB.arbOff = AHTraderDB.arbOff or {}
  elseif event == "AUCTION_HOUSE_SHOW" then
    local af = ahFrame()
    if af and not af.ahtButton then
      local b = CreateFrame("Button", nil, af, "UIPanelButtonTemplate")
      b:SetSize(90, 20); b:SetPoint("TOPRIGHT", af, "TOPRIGHT", -60, -2); b:SetText("AH Trader")
      -- keep the button above the window's own title bar / skin overlays
      b:SetFrameStrata("DIALOG")
      b:SetScript("OnClick", safe(toggleWindow))
      af.ahtButton = b
    end
  elseif event == "AUCTION_HOUSE_CLOSED" then
    uiCall("hide")
    waitingForScan = false
    pendingSearch, deep = nil, nil
    if quick then quick = nil; say("Aukce zavrena - rychly scan prerusen.") end
  elseif event == "AUCTION_ITEM_LIST_UPDATE" or event == "REPLICATE_ITEM_LIST_UPDATE" then
    -- classic: a browse page has at most 50 rows, a full (getAll) scan thousands;
    -- modern: REPLICATE_ITEM_LIST_UPDATE only comes from a full scan (ours or Auctionator's)
    local n = auctionList()
    -- the client repeats this event for one scan (batches, item info arriving): handle a scan once
    if n and n > 200 and not seenScan("rep", n) then
      AHTraderDB.lastScan = now()
      waitingForScan = false
      scanToken = scanToken + 1
      local token = scanToken
      C_Timer.After(2, function() if token == scanToken then AHT:Process() end end)
    end
  elseif event == "AUCTION_HOUSE_BROWSE_RESULTS_UPDATED" or event == "AUCTION_HOUSE_BROWSE_RESULTS_ADDED" then
    if quick then
      quickStep() -- our own quick scan: ask for the next page or finish
    elseif fullBrowseResults() and not seenScan("browse", browseCount()) then
      -- a summary scan (e.g. Auctionator's) arrives in many batches; react once it is complete
      scanToken = scanToken + 1
      local token = scanToken
      C_Timer.After(2, function() if token == scanToken then AHT:ProcessBrowse() end end)
    end
  elseif event == "AUCTION_HOUSE_THROTTLED_SYSTEM_READY" then
    if quick and quick.pending == "send" then quickSend()
    elseif quick and quick.pending == "more" then quickStep()
    elseif pendingSearch then runSearch()
    elseif deep and deep.wait then deepNext() end
  elseif event == "COMMODITY_SEARCH_RESULTS_UPDATED" or event == "COMMODITY_SEARCH_RESULTS_ADDED" then
    if arg1 then ns.applyDepth(arg1); deepGot(arg1) end
  elseif event == "ITEM_SEARCH_RESULTS_UPDATED" or event == "ITEM_SEARCH_RESULTS_ADDED" then
    if type(arg1) == "table" and arg1.itemID then ns.applyDepth(arg1.itemID, arg1); deepGot(arg1.itemID) end
  elseif event == "AUCTION_HOUSE_BROWSE_FAILURE" then
    if quick then C_Timer.After(1, function() if quick then quickStep() end end) end
  end
end)
local EVENTS = { "ADDON_LOADED", "AUCTION_HOUSE_SHOW", "AUCTION_HOUSE_CLOSED" }
if MODERN then
  tinsert(EVENTS, "REPLICATE_ITEM_LIST_UPDATE")
  tinsert(EVENTS, "AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
  tinsert(EVENTS, "AUCTION_HOUSE_BROWSE_RESULTS_ADDED")
  tinsert(EVENTS, "AUCTION_HOUSE_THROTTLED_SYSTEM_READY")
  tinsert(EVENTS, "AUCTION_HOUSE_BROWSE_FAILURE")
  for _, e in ipairs({ "COMMODITY_SEARCH_RESULTS_UPDATED", "COMMODITY_SEARCH_RESULTS_ADDED",
                      "ITEM_SEARCH_RESULTS_UPDATED", "ITEM_SEARCH_RESULTS_ADDED" }) do tinsert(EVENTS, e) end
else
  tinsert(EVENTS, "AUCTION_ITEM_LIST_UPDATE")
end
for _, e in ipairs(EVENTS) do
  -- pcall: an event this client does not know must not break loading
  pcall(AHT.RegisterEvent, AHT, e)
end

SLASH_AHTRADER1 = "/aht"
SlashCmdList.AHTRADER = safe(function(msg)
  local cmd, arg = (msg or ""):match("^(%S*)%s*(.-)$")
  if cmd == "scan" then
    AHT:QuickScan(true)
  elseif cmd == "full" then
    AHT:FullScan() -- the real full scan (ReplicateItems); the Forever servers do not seem to answer it
  elseif cmd == "quick" then
    AHT:QuickScan()
  elseif cmd == "popup" then
    AHTraderDB.popup = not AHTraderDB.popup
    say("automaticke okno po scanu: " .. (AHTraderDB.popup and "zapnuto" or "vypnuto"))
  elseif cmd == "snipe" and tonumber(arg) then
    AHTraderDB.opt.snipeMin = tonumber(arg)
    say("minimalni zisk vendor snipu: " .. money(AHTraderDB.opt.snipeMin))
    ns.reanalyze()
  elseif cmd == "gear" then
    AHTraderDB.gear = not AHTraderDB.gear
    say("zbrane a brneni v obchodech pod trhem / mezi aukcemi: " .. (AHTraderDB.gear and "zapnuto" or "vypnuto (odhad prodeju u nich nefunguje)"))
    ns.reanalyze()
  elseif cmd == "info" then
    say(dataInfo() .. ", aukce: " .. ns.HOUSE_CZ[currentHouse()] .. ", API: " .. (MODERN and "moderni" or "klasicke")
        .. ", mapa " .. tostring(C_Map and C_Map.GetBestMapForUnit and C_Map.GetBestMapForUnit("player"))
        .. ", cely scan " .. (scanWait() > 0 and ("za " .. mmss(scanWait())) or "jde hned"))
  else
    uiCall("show", currentHouse())
    say("/aht - okno, /aht quick - rychly scan, /aht scan - cely scan, /aht popup, /aht gear, /aht snipe 100, /aht info")
  end
end)
