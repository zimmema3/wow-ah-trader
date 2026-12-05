-- AH Trader: after a full auction scan (ours or Auctionator's) list vendor snipes,
-- buys below the 7-day median and Alliance <-> Blackwater arbitrage.
-- Read-only: it never buys anything, clicking a row only fills the search box.
-- Works with the modern auction house (C_AuctionHouse.ReplicateItems, WoW Forever / Mainline
-- client) and with the classic one (QueryAuctionItems getAll) - whichever the client has.
local ADDON = ...
local AHT = CreateFrame("Frame")
local D -- AHTRADER_DATA (may be nil)
local results, scanToken, processing = {}, 0, false
local ui

local DEFAULTS = { popup = true, snipeMin = nil }
-- Stranglethorn / Cape of STV, Tanaris, Winterspring (classic and modern uiMapIDs)
local NEUTRAL_MAPS = { [1434] = true, [1446] = true, [1452] = true, [224] = true, [210] = true, [71] = true, [83] = true }
local NEUTRAL_ZONES = { ["Booty Bay"] = true, ["Gadgetzan"] = true, ["Everlook"] = true,
                        ["Stranglethorn Vale"] = true, ["Tanaris"] = true, ["Winterspring"] = true }
local HOUSE_CZ = { alliance = "Aliance", horde = "Horda", blackwater = "Blackwater" }
local CHUNK = 1000 -- auctions processed per frame

local AH = C_AuctionHouse
local MODERN = AH and AH.ReplicateItems and AH.GetNumReplicateItems and true or false
local GetInfo = (C_Item and C_Item.GetItemInfo) or GetItemInfo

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

local function say(msg) DEFAULT_CHAT_FRAME:AddMessage("|cfff47230AH Trader:|r " .. msg) end
local function money(c) return GetCoinTextureString(math.floor((c or 0) + 0.5)) end

local function currentHouse()
  local map = C_Map and C_Map.GetBestMapForUnit and C_Map.GetBestMapForUnit("player")
  if (map and NEUTRAL_MAPS[map]) or NEUTRAL_ZONES[GetZoneText() or ""] or NEUTRAL_ZONES[GetSubZoneText() or ""] then
    return "blackwater"
  end
  return UnitFactionGroup("player") == "Horde" and "horde" or "alliance"
end

local function cfg(key, default)
  if D and D[key] ~= nil then return D[key] end
  return default
end

local function cutOf(house)
  if D and D.cut and D.cut[house] then return D.cut[house] end
  return house == "blackwater" and 0.15 or 0.05
end

local function vendorPrice(id)
  if D and D.vendor and D.vendor[id] then return D.vendor[id] end
  local p = select(11, GetInfo(id))
  return p or 0
end

-- ------------------------------------------------------------------ analysis

-- buy lots (sorted by unit price) while unit < maxUnit, at most capQty pieces
local function takeLots(lots, maxUnit, capQty, netUnit)
  local qty, cost, profit = 0, 0, 0
  for _, l in ipairs(lots) do
    if l.unit >= maxUnit or qty >= capQty then break end
    qty = qty + l.count
    cost = cost + l.buyout
    profit = profit + l.count * netUnit - l.buyout
  end
  return qty, cost, profit
end

local function analyze(items, house)
  local out = {}
  local und = cfg("undercut", 0.01)
  local minRoi, minProfit = cfg("minRoi", 0.10), cfg("minProfit", 2000)
  local minSold = cfg("minDailySold", 5)
  local snipeMin = AHTraderDB.snipeMin or cfg("snipeMinProfit", 50)
  local exclude, suspect = (D and D.exclude) or {}, (D and D.suspect) or {}
  local mine = D and D.h and D.h[house]

  for id, it in pairs(items) do
    table.sort(it.lots, function(a, b) return a.unit < b.unit end)

    -- 1) vendor snipe: whole stacks cheaper than what an NPC pays
    local v = vendorPrice(id)
    if v > 0 and not exclude[id] and not suspect[house .. ":" .. id] then
      local qty, cost, profit = 0, 0, 0
      for _, l in ipairs(it.lots) do
        local p = v * l.count - l.buyout
        if p > 0 then qty, cost, profit = qty + l.count, cost + l.buyout, profit + p end
      end
      if profit >= snipeMin then
        out[#out + 1] = { kind = "Vendor", id = id, name = it.name, link = it.link, qty = qty, cost = cost, profit = profit }
      end
    end

    -- 2) below the 7-day median of this house
    local h = mine and mine[id]
    if h and h[1] > 0 and h[2] >= minSold then
      local net = h[1] * (1 - und) * (1 - cutOf(house))
      local qty, cost, profit = takeLots(it.lots, cfg("dealThreshold", 0.75) * h[1], math.max(1, h[2] * 3), net)
      if qty > 0 and profit >= minProfit and cost > 0 and profit / cost >= minRoi then
        out[#out + 1] = { kind = "Pod trhem", id = id, name = it.name, link = it.link, qty = qty, cost = cost,
                          profit = profit, note = "median " .. money(h[1]) }
      end
    end

    -- 3) arbitrage: buy here, sell on another house from the data file
    if D and D.h and D.houses then
      for _, other in ipairs(D.houses) do
        local o = other ~= house and D.h[other] and D.h[other][id]
        if o and o[1] > 0 and o[2] >= minSold then
          local ref = o[1]
          if o[3] > 0 and o[3] < ref then ref = o[3] end
          local sell = ref * (1 - und)
          local transfer = 0
          if (house == "horde" and other == "alliance") or (house == "alliance" and other == "horde") then
            transfer = sell * cutOf("blackwater")
          end
          local net = sell * (1 - cutOf(other)) - transfer
          local qty, cost, profit = takeLots(it.lots, net, math.max(1, o[2] * 3), net)
          if qty > 0 and profit >= minProfit and cost > 0 and profit / cost >= minRoi then
            out[#out + 1] = { kind = "-> " .. HOUSE_CZ[other], id = id, name = it.name, link = it.link, qty = qty,
                              cost = cost, profit = profit, note = "prodej za " .. money(sell) }
          end
        end
      end
    end
  end
  table.sort(out, function(a, b) return a.profit > b.profit end)
  return out
end

-- ------------------------------------------------------------------ UI

local ROWS, ROW_H = 14, 20

local function searchFor(r)
  local name = r.name or GetInfo(r.id)
  if not name then return end
  if MODERN then
    local bar = AuctionHouseFrame and AuctionHouseFrame.SearchBar
    local ok = bar and pcall(function()
      if AuctionHouseFrame.SetDisplayMode and AuctionHouseFrameDisplayMode then
        AuctionHouseFrame:SetDisplayMode(AuctionHouseFrameDisplayMode.Buy)
      end
      bar.SearchBox:SetText(name)
      bar:StartSearch()
    end)
    if not ok then say("Hledej: " .. name) end
    return
  end
  if AuctionFrameTab1 and AuctionFrameTab_OnClick then AuctionFrameTab_OnClick(AuctionFrameTab1) end
  if BrowseName and AuctionFrameBrowse_Search then
    BrowseName:SetText(name)
    AuctionFrameBrowse_Search()
  else
    say("Hledej: " .. name)
  end
end

local function refreshRows()
  if not ui then return end
  local offset = FauxScrollFrame_GetOffset(ui.scroll)
  FauxScrollFrame_Update(ui.scroll, #results, ROWS, ROW_H)
  for i = 1, ROWS do
    local row, r = ui.rows[i], results[i + offset]
    if r then
      row.r = r
      row.kind:SetText(r.kind)
      row.item:SetText(r.link or r.name or ("item " .. r.id))
      row.qty:SetText(r.qty)
      row.cost:SetText(money(r.cost))
      row.profit:SetText(money(r.profit))
      row:Show()
    else
      row.r = nil
      row:Hide()
    end
  end
  local total = 0
  for _, r in ipairs(results) do total = total + r.profit end
  ui.footer:SetText(#results .. " prilezitosti | zisk celkem " .. money(total) .. "  (deposit neni zapocteny)")
end

local function buildUI()
  if ui then return ui end
  local f = CreateFrame("Frame", "AHTraderFrame", UIParent, "BasicFrameTemplateWithInset")
  f:SetSize(620, 30 + 26 + ROWS * ROW_H + 50)
  f:SetPoint("CENTER", 220, 40)
  f:SetFrameStrata("HIGH")
  f:SetMovable(true); f:EnableMouse(true); f:RegisterForDrag("LeftButton")
  f:SetScript("OnDragStart", f.StartMoving); f:SetScript("OnDragStop", f.StopMovingOrSizing)
  f.TitleText = f.TitleText or f:CreateFontString(nil, "OVERLAY", "GameFontHighlight")
  f.TitleText:SetPoint("TOP", 0, -5)
  tinsert(UISpecialFrames, "AHTraderFrame")

  local scan = CreateFrame("Button", nil, f, "UIPanelButtonTemplate")
  scan:SetSize(110, 22); scan:SetPoint("TOPLEFT", 12, -28); scan:SetText("Scan vse")
  scan:SetScript("OnClick", function() AHT:FullScan() end)
  f.status = f:CreateFontString(nil, "OVERLAY", "GameFontNormalSmall")
  f.status:SetPoint("LEFT", scan, "RIGHT", 10, 0)
  f.status:SetJustifyH("LEFT")

  local cols = { { "kind", 90, "Typ" }, { "item", 230, "Item" }, { "qty", 50, "Kusu" }, { "cost", 105, "Cena" }, { "profit", 105, "Zisk" } }
  local x = 14
  for _, c in ipairs(cols) do
    local h = f:CreateFontString(nil, "OVERLAY", "GameFontNormalSmall")
    h:SetPoint("TOPLEFT", x, -56); h:SetWidth(c[2]); h:SetJustifyH((c[1] == "kind" or c[1] == "item") and "LEFT" or "RIGHT")
    h:SetText(c[3]); x = x + c[2]
  end

  f.scroll = CreateFrame("ScrollFrame", "AHTraderScroll", f, "FauxScrollFrameTemplate")
  f.scroll:SetPoint("TOPLEFT", 8, -72); f.scroll:SetPoint("BOTTOMRIGHT", -30, 34)
  f.scroll:SetScript("OnVerticalScroll", function(self, off) FauxScrollFrame_OnVerticalScroll(self, off, ROW_H, refreshRows) end)

  f.rows = {}
  for i = 1, ROWS do
    local row = CreateFrame("Button", nil, f)
    row:SetSize(590, ROW_H)
    row:SetPoint("TOPLEFT", 12, -72 - (i - 1) * ROW_H)
    row:SetHighlightTexture("Interface\\QuestFrame\\UI-QuestTitleHighlight", "ADD")
    local x2 = 2
    for _, c in ipairs(cols) do
      local t = row:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
      t:SetPoint("LEFT", x2, 0); t:SetWidth(c[2] - 6)
      t:SetJustifyH((c[1] == "kind" or c[1] == "item") and "LEFT" or "RIGHT")
      t:SetWordWrap(false)
      row[c[1]] = t; x2 = x2 + c[2]
    end
    row:SetScript("OnClick", function(self) if self.r then searchFor(self.r) end end)
    row:SetScript("OnEnter", function(self)
      if not self.r then return end
      GameTooltip:SetOwner(self, "ANCHOR_RIGHT")
      GameTooltip:SetItemByID(self.r.id)
      if self.r.note then GameTooltip:AddLine(self.r.note, 1, 1, 1) end
      GameTooltip:AddLine("Klik = vyhledat v aukci", 0.6, 0.6, 0.6)
      GameTooltip:Show()
    end)
    row:SetScript("OnLeave", function() GameTooltip:Hide() end)
    f.rows[i] = row
  end

  f.footer = f:CreateFontString(nil, "OVERLAY", "GameFontNormalSmall")
  f.footer:SetPoint("BOTTOMLEFT", 14, 12)
  f:Hide()
  ui = f
  return f
end

local function dataInfo()
  if not D then return "bez dat z webu - jen vendor snipy" end
  return "data z webu: " .. (D.ts or "?"):sub(1, 16):gsub("T", " ") .. " UTC"
end

local function showResults(house)
  buildUI()
  ui.TitleText:SetText("AH Trader - " .. HOUSE_CZ[house])
  ui.status:SetText(dataInfo())
  refreshRows()
  ui:Show()
end

-- ------------------------------------------------------------------ scanning

function AHT:Process()
  local n, info, link = auctionList()
  if processing or n == 0 then return end
  processing = true
  local house = currentHouse()
  local items, i = {}, 1
  if ui then ui.status:SetText("Zpracovavam " .. n .. " aukci...") end
  local function step()
    local last = math.min(n, i + CHUNK - 1)
    for k = i, last do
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
    i = last + 1
    if i <= n then
      C_Timer.After(0, step)
    else
      results = analyze(items, house)
      processing = false
      say(string.format("scan %d aukci: %d prilezitosti (%s).", n, #results, dataInfo()))
      if AHTraderDB.popup and #results > 0 then
        showResults(house)
        PlaySound(SOUNDKIT and SOUNDKIT.AUCTION_WINDOW_OPEN or 5274)
      elseif ui and ui:IsShown() then
        showResults(house)
      end
    end
  end
  step()
end

function AHT:FullScan()
  local f = ahFrame()
  if not (f and f:IsShown()) then return say("Nejdriv otevri aukci.") end
  say("Spoustim cely scan aukce (jde jen jednou za 15 minut)...")
  if MODERN then
    AH.ReplicateItems()
  else
    local _, canAll = CanSendAuctionQuery()
    if not canAll then return say("Cely scan jde jen jednou za 15 minut - zkus to za chvili.") end
    QueryAuctionItems("", nil, nil, 0, nil, nil, true, false, nil)
  end
end

AHT:SetScript("OnEvent", function(self, event, arg1)
  if event == "ADDON_LOADED" and arg1 == ADDON then
    AHTraderDB = AHTraderDB or {}
    for k, v in pairs(DEFAULTS) do if AHTraderDB[k] == nil then AHTraderDB[k] = v end end
    D = AHTRADER_DATA
  elseif event == "AUCTION_HOUSE_SHOW" then
    local af = ahFrame()
    if af and not af.ahtButton then
      local b = CreateFrame("Button", nil, af, "UIPanelButtonTemplate")
      b:SetSize(90, 20); b:SetPoint("TOPRIGHT", af, "TOPRIGHT", -60, -2); b:SetText("AH Trader")
      b:SetScript("OnClick", function() if ui and ui:IsShown() then ui:Hide() else showResults(currentHouse()) end end)
      af.ahtButton = b
    end
  elseif event == "AUCTION_HOUSE_CLOSED" then
    if ui then ui:Hide() end
  elseif event == "AUCTION_ITEM_LIST_UPDATE" or event == "REPLICATE_ITEM_LIST_UPDATE" then
    -- classic: a browse page has at most 50 rows, a full (getAll) scan thousands;
    -- modern: REPLICATE_ITEM_LIST_UPDATE only comes from a full scan (ours or Auctionator's)
    local n = auctionList()
    if n and n > 200 then
      scanToken = scanToken + 1
      local token = scanToken
      C_Timer.After(2, function() if token == scanToken then AHT:Process() end end)
    end
  end
end)
for _, e in ipairs({ "ADDON_LOADED", "AUCTION_HOUSE_SHOW", "AUCTION_HOUSE_CLOSED",
                    MODERN and "REPLICATE_ITEM_LIST_UPDATE" or "AUCTION_ITEM_LIST_UPDATE" }) do
  AHT:RegisterEvent(e)
end

SLASH_AHTRADER1 = "/aht"
SlashCmdList.AHTRADER = function(msg)
  local cmd, arg = (msg or ""):match("^(%S*)%s*(.-)$")
  if cmd == "scan" then
    AHT:FullScan()
  elseif cmd == "popup" then
    AHTraderDB.popup = not AHTraderDB.popup
    say("automaticke okno po scanu: " .. (AHTraderDB.popup and "zapnuto" or "vypnuto"))
  elseif cmd == "snipe" and tonumber(arg) then
    AHTraderDB.snipeMin = tonumber(arg)
    say("minimalni zisk vendor snipu: " .. money(AHTraderDB.snipeMin))
  elseif cmd == "info" then
    say(dataInfo() .. ", aukce: " .. HOUSE_CZ[currentHouse()] .. ", API: " .. (MODERN and "moderni" or "klasicke")
        .. ", mapa " .. tostring(C_Map and C_Map.GetBestMapForUnit and C_Map.GetBestMapForUnit("player")))
  else
    showResults(currentHouse())
    say("/aht scan - cely scan, /aht popup - zap/vyp okno po scanu, /aht snipe 100 - min. zisk snipu v medacich, /aht info")
  end
end
