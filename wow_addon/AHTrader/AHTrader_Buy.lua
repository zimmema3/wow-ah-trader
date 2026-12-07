-- Fast buy for the selected opportunity: one key press (or click) = one step of one purchase.
-- The game allows buying only from a hardware event, so nothing here ever buys on its own:
--   commodities (materials): press 1 = ask the server for the price of N pieces,
--                            press 2 = confirm it (only if the quoted price is still worth it)
--   other items:             every press buys the cheapest single auction that is still worth it
-- The price limit is the one the analysis used (vendor price, % of median, net price elsewhere).
local ADDON, ns = ...
ns = ns or {}
local AH = C_AuctionHouse
local B = { stage = nil }   -- stage: nil | "load" | "quote" | "confirm" | "buying"
ns.buy = B

local function say(m) DEFAULT_CHAT_FRAME:AddMessage("|cfff47230AH Trader:|r " .. m) end
local function money(c) return ns.money(c) end
local function now() return GetTime and GetTime() or time() end

local function setLabel(text)
  B.label = text
  if ns.ui and ns.ui.buyLabel then pcall(ns.ui.buyLabel, text) end
end

local function reset(text)
  B.stage, B.id, B.qty, B.total, B.at, B.maxUnit = nil, nil, nil, nil, nil, nil
  setLabel(text or "Koupit (klavesa)")
end

local function sorts()
  local price = (Enum and Enum.AuctionHouseSortOrder and Enum.AuctionHouseSortOrder.Price) or 0
  return { { sortOrder = price, reverseSort = false } }
end

-- ask the server for every offer of the item (results come as search events)
local function load(id)
  local key = (ns.itemKeys and ns.itemKeys[id]) or (AH.MakeItemKey and AH.MakeItemKey(id))
  if key then pcall(AH.SendSearchQuery, key, sorts(), true) end
end

-- commodity offers under the limit: total pieces and their price
local function commodityPlan(id, maxUnit, cap)
  local n = AH.GetNumCommoditySearchResults and AH.GetNumCommoditySearchResults(id) or 0
  local qty, cost = 0, 0
  for i = 1, n do
    local r = AH.GetCommoditySearchResultInfo(id, i)
    if r and r.unitPrice then
      if r.unitPrice > maxUnit or qty >= cap then break end
      local q = math.min((r.quantity or 0) - (r.numOwnerItems or 0), cap - qty)
      if q > 0 then qty, cost = qty + q, cost + q * r.unitPrice end
    end
  end
  return qty, cost, n
end

-- cheapest non-commodity auction under the limit (not your own)
local function itemPick(id, maxUnit)
  local key = ns.itemKeys and ns.itemKeys[id]
  if not (key and AH.GetNumItemSearchResults) then return nil, 0 end
  local n = AH.GetNumItemSearchResults(key) or 0
  local best
  for i = 1, n do
    local r = AH.GetItemSearchResultInfo(key, i)
    local q = r and (r.quantity or 1) or 0
    if r and r.buyoutAmount and r.auctionID and q > 0 and not r.containsOwnerItem
       and r.buyoutAmount / q <= maxUnit and (not best or r.buyoutAmount / q < best.buyoutAmount / (best.quantity or 1)) then
      best = r
    end
  end
  return best, n
end

-- what the key buys: the watched item, else the selected opportunity
local function target()
  local w = B.watch
  if w then return { id = w.id, maxUnit = w.maxUnit } end
  local r = ns.selectedRow
  if r and r.maxUnit then return { id = r.id, maxUnit = r.maxUnit, cap = r.depth and r.qty or nil } end
end

-- the key / button handler
function B.press()
  local r = target()
  local f = ns.ahFrame and ns.ahFrame()
  if not (f and f:IsShown()) then return say("Nejdriv otevri aukci.") end
  if not r then return say("Vyber v Prilezitostech radek, ktery chces koupit (nebo zapni Hlidat).") end
  if not (AH and AH.StartCommoditiesPurchase) then return say("Rychly nakup na tomhle klientu nejde.") end
  local id, maxUnit = r.id, r.maxUnit
  B.alert = nil
  if B.id and B.id ~= id then
    if B.stage == "quote" or B.stage == "confirm" then pcall(AH.CancelCommoditiesPurchase) end
    reset()
  end

  -- step 2 of a commodity purchase: confirm the quoted price
  if B.stage == "confirm" then
    if now() - (B.at or 0) > 20 then   -- quotes expire; ask again
      pcall(AH.CancelCommoditiesPurchase)
      reset()
      return B.press()
    end
    B.stage = "buying"
    setLabel("Kupuju...")
    AH.ConfirmCommoditiesPurchase(id, B.qty)
    return
  end
  if B.stage == "quote" or B.stage == "buying" then return end

  -- commodity: offers loaded by the search?
  local cap = r.cap or math.huge
  local qty, cost, n = commodityPlan(id, maxUnit, cap)
  if qty > 0 then
    B.stage, B.id, B.qty, B.total, B.at, B.maxUnit = "quote", id, qty, cost, now(), maxUnit
    setLabel("Ptam se na cenu...")
    AH.StartCommoditiesPurchase(id, qty)
    return
  end
  -- other items: one auction per press
  local best, m = itemPick(id, maxUnit)
  if best then
    B.stage, B.id = "buying", id
    setLabel("Kupuju...")
    AH.PlaceBid(best.auctionID, best.buyoutAmount)
    return
  end
  if n > 0 or m > 0 then
    reset()
    return say("Uz tam neni nic do " .. money(maxUnit) .. " / ks.")
  end
  -- nothing loaded yet: load the offers, the next press buys
  B.stage, B.id = "load", id
  setLabel("Nacitam nabidky...")
  load(id)
end

-- after a click on a row: load the offers in advance, so the first press already asks for the price
function B.prefetch(id, tries)
  local r = ns.selectedRow
  if B.stage or not (r and r.id == id and r.maxUnit) then return end
  local f = ns.ahFrame and ns.ahFrame()
  if not (f and f:IsShown()) then return end
  tries = tries or 0
  if AH.IsThrottledMessageSystemReady and not AH.IsThrottledMessageSystemReady() then
    if tries < 5 then C_Timer.After(1, function() B.prefetch(id, tries + 1) end) end
    return
  end
  B.stage, B.id = "load", id
  setLabel("Nacitam nabidky...")
  load(id)
  -- no answer (e.g. nothing listed any more): unlock the button
  C_Timer.After(5, function() if B.stage == "load" and B.id == id then reset() end end)
end

-- key binding (Esc > Key Bindings > AddOns > AH Trader)
BINDING_HEADER_AHTRADER = "AH Trader"
BINDING_NAME_AHTRADER_BUY = "Koupit vybranou prilezitost"
function AHTrader_BuyKey() ns.safe(B.press)() end

-- ------------------------------------------------------------------ watch ("Hlidat")
-- Keeps searching one item (a read-only query, as often as the AH throttle allows) and beeps when
-- something is listed under the limit. Buying stays manual: Enter = price, Enter = confirm.
local WATCH_EVERY = 2   -- seconds between searches (the server's throttle may make it slower)

local function watchLabel(text)
  if ns.ui and ns.ui.watchLabel then pcall(ns.ui.watchLabel, text) end
end

local function alarm(text)
  pcall(PlaySound, (SOUNDKIT and SOUNDKIT.RAID_WARNING) or 8959, "Master")
  if FlashClientIcon then pcall(FlashClientIcon) end
  if RaidNotice_AddMessage and RaidWarningFrame then
    pcall(RaidNotice_AddMessage, RaidWarningFrame, text, { r = 0.3, g = 1, b = 0.3 })
  end
  say(text)
end

local watchTick
watchTick = function(token)
  local w = B.watch
  if not (w and w.token == token) then return end
  local f = ns.ahFrame and ns.ahFrame()
  if not (f and f:IsShown()) then return B.stopWatch() end
  -- pause while you are buying, and give way to the AH throttle
  local free = not B.stage and (not AH.IsThrottledMessageSystemReady or AH.IsThrottledMessageSystemReady())
  if free then
    w.searches = w.searches + 1
    load(w.id)
  end
  C_Timer.After(free and WATCH_EVERY or 0.5, function() watchTick(token) end)
end

function B.startWatch(id, maxUnit)
  if not (id and maxUnit and maxUnit > 0) then return say("Neni limit ceny - vyber radek v Prilezitostech nebo item s vendor cenou.") end
  local f = ns.ahFrame and ns.ahFrame()
  if not (f and f:IsShown()) then return say("Nejdriv otevri aukci.") end
  B.watch = { id = id, maxUnit = maxUnit, token = ((B.watch and B.watch.token) or 0) + 1, searches = 0, seen = 0 }
  B.alert = nil
  say("Hlidam " .. ns.itemName(id) .. " do " .. money(maxUnit) .. " / ks. Pipne, kdyz se objevi - pak Enter = cena, Enter = koupit.")
  watchLabel("Hlidam (klik = stop)")
  watchTick(B.watch.token)
end

function B.stopWatch()
  if not B.watch then return end
  say("Hlidani " .. ns.itemName(B.watch.id) .. " vypnuto (" .. B.watch.searches .. " hledani).")
  B.watch, B.alert = nil, nil
  watchLabel("Hlidat (pipne)")
end

function B.toggleWatch()
  if B.watch then return B.stopWatch() end
  local r = ns.selectedRow
  local id = (r and r.id) or ns.selectedId
  local maxUnit = r and r.maxUnit
  if not maxUnit and id then
    local v = ns.vendorPrice and ns.vendorPrice(id) or 0
    if v > 1 then maxUnit = v - 1 end   -- no opportunity row: watch for listings under the vendor price
  end
  B.startWatch(id, maxUnit)
end

function B.watching(id) return B.watch ~= nil and B.watch.id == id end

-- offers of an item arrived (called from the core's search events)
function B.onResults(id)
  if B.stage == "load" and B.id == id then
    local r = ns.selectedRow
    reset(r and r.id == id and "Koupit (klavesa) - nabidky nactene" or nil)
  end
  local w = B.watch
  if w and w.id == id and not B.stage then
    local qty, cost = commodityPlan(id, w.maxUnit, math.huge)
    if qty == 0 then
      local best = itemPick(id, w.maxUnit)
      if best then qty, cost = best.quantity or 1, best.buyoutAmount end
    end
    if qty > 0 and qty > w.seen then
      B.alert = true
      alarm(string.format("%s: %d ks za %s (do %s / ks) - ENTER!", ns.itemName(id), qty, money(cost), money(w.maxUnit)))
      setLabel("KOUPIT " .. qty .. " ks - Enter")
    elseif qty == 0 and B.alert then
      B.alert = nil
      setLabel("Koupit (klavesa)")
    end
    w.seen = qty
  end
end

-- Enter in the game's own auction window = click its visible Buy / confirm button.
-- Only while the auction house is open (an override binding, removed when it closes), and each
-- press is one click on Blizzard's button: the game's own confirmations and price checks stay.
local function shownButton(b)
  return b and b.IsVisible and b:IsVisible() and (not b.IsEnabled or b:IsEnabled()) and b or nil
end

local function blizzardBuyButton()
  local ah = AuctionHouseFrame
  -- confirmations first (the second press)
  local popup = StaticPopup_FindVisible and (StaticPopup_FindVisible("BUYOUT_AUCTION") or StaticPopup_FindVisible("BID_AUCTION"))
  if popup then
    local b = popup.button1 or (popup.GetName and _G[popup:GetName() .. "Button1"])
    if shownButton(b) then return b end
  end
  if not ah then return nil end
  local paths = {
    function() return ah.BuyDialog and ah.BuyDialog.BuyNowButton end,                        -- commodities: confirm
    function() return ah.CommoditiesBuyFrame.BuyDisplay.BuyButton end,                       -- commodities: Buy Now
    function() return ah.ItemBuyFrame.BuyoutFrame.BuyoutButton end,                          -- items: Buy Now
  }
  for _, get in ipairs(paths) do
    local ok, b = pcall(get)
    if ok and shownButton(b) then return b end
  end
end

local enterButton = CreateFrame("Button", "AHTraderEnterBuy", UIParent)
enterButton:SetScript("OnClick", ns.safe(function()
  if B.alert or B.stage == "quote" or B.stage == "confirm" then
    return B.press()
  end
  local b = blizzardBuyButton()
  if b then b:Click() end
end))

local enterOwner = CreateFrame("Frame")
function B.applyEnter()
  if not (SetOverrideBindingClick and ClearOverrideBindings) then return end
  if InCombatLockdown and InCombatLockdown() then return end
  ClearOverrideBindings(enterOwner)
  local f = ns.ahFrame and ns.ahFrame()
  if AHTraderDB and AHTraderDB.enterBuy ~= false and f and f:IsShown() then
    SetOverrideBindingClick(enterOwner, true, "ENTER", "AHTraderEnterBuy")
  end
end

local ev = CreateFrame("Frame")
ev:SetScript("OnEvent", ns.safe(function(_, event, a1, a2)
  if event == "COMMODITY_PRICE_UPDATED" then
    if B.stage ~= "quote" then return end
    local unit, total = a1, a2
    local maxUnit = B.maxUnit or 0
    if unit and unit <= maxUnit and total and total <= (B.total or 0) * 1.02 + 1 then
      B.stage, B.at = "confirm", now()
      setLabel("POTVRDIT: " .. B.qty .. " ks za " .. money(total))
      say(string.format("Cena %d ks: %s (%s / ks). Zmackni znovu pro potvrzeni.", B.qty, money(total), money(unit)))
    else
      pcall(AH.CancelCommoditiesPurchase)
      say("Cena se zmenila (" .. money(unit or 0) .. " / ks, limit " .. money(maxUnit) .. ") - nekupuju.")
      local id = B.id
      reset()
      if id then load(id) end
    end
  elseif event == "COMMODITY_PRICE_UNAVAILABLE" then
    if B.stage == "quote" then say("Server cenu nedal - nekdo to asi vykoupil.") ; reset() end
  elseif event == "COMMODITY_PURCHASE_SUCCEEDED" then
    local id, qty, total = B.id, B.qty, B.total
    say("Koupeno: " .. (qty or "?") .. " ks " .. (id and ns.itemName(id) or "") .. " za cca " .. money(total or 0))
    reset()
    if id then load(id) end
  elseif event == "COMMODITY_PURCHASE_FAILED" then
    say("Nakup se nepovedl (nekdo byl rychlejsi nebo malo zlata).")
    local id = B.id
    reset()
    if id then load(id) end
  elseif event == "AUCTION_HOUSE_PURCHASE_COMPLETED" then
    if B.stage == "buying" then
      local id = B.id
      say("Koupeno: " .. (id and ns.itemName(id) or "aukce") .. ". Zmackni znovu pro dalsi kus.")
      reset()
      if id then load(id) end
    end
  elseif event == "AUCTION_HOUSE_SHOW" then
    B.applyEnter()
  elseif event == "AUCTION_HOUSE_SHOW_ERROR" or event == "AUCTION_HOUSE_CLOSED" then
    if B.stage then reset() end
    if event == "AUCTION_HOUSE_CLOSED" then
      if B.watch then B.stopWatch() end
      -- the AH frame may still count as shown in this event: drop the Enter override directly
      if ClearOverrideBindings and not (InCombatLockdown and InCombatLockdown()) then ClearOverrideBindings(enterOwner) end
    end
  end
end))
for _, e in ipairs({ "COMMODITY_PRICE_UPDATED", "COMMODITY_PRICE_UNAVAILABLE", "COMMODITY_PURCHASE_SUCCEEDED",
                     "COMMODITY_PURCHASE_FAILED", "AUCTION_HOUSE_PURCHASE_COMPLETED", "AUCTION_HOUSE_SHOW_ERROR",
                     "AUCTION_HOUSE_CLOSED", "AUCTION_HOUSE_SHOW" }) do
  pcall(ev.RegisterEvent, ev, e)
end
