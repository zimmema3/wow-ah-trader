-- AH Trader window: tabs Opportunities / Materials / Settings and an item detail panel.
-- All numbers come from the core (AHTrader.lua) through the shared namespace `ns`.
local ADDON, ns = ...
ns = ns or {}
local U = { tab = "opp" }   -- window state
local ui                    -- the main frame (global AHTraderFrame)

-- the window can be resized with the grip in the bottom right corner (size is saved);
-- W0 x H0 is the default size the column widths below are made for
local W0, H0 = 1250, 660
local MIN_W, MIN_H, MAX_W, MAX_H = 1120, 380, 2560, 1440
local ROW_H = 20
local LIST_TOP = -126       -- y of the first list row
local LIST_BOTTOM = 44      -- space under the last row (footer)
local FLEX_MIN = 100        -- the item column shrinks down to this on a narrow window
local DETAIL_W = 262
U.w, U.h = W0, H0

local function num(v, default) if type(v) == "number" then return v end return default end

local function st()        -- persisted UI state (filters, last tab)
  AHTraderDB.ui = AHTraderDB.ui or {}
  local s = AHTraderDB.ui
  s.oppType = s.oppType or "all"
  s.oppGroup = s.oppGroup or "all"
  s.matGroup = s.matGroup or "all"
  s.matSort = s.matSort or "signal"
  return s
end

local function text(v) if type(v) == "string" then return v end return "" end

local function color(s, c) return "|cff" .. c .. s .. "|r" end
local function signed(x, s)
  if x == nil then return "" end
  if x >= 0.005 then return color(s, "40ff40") elseif x <= -0.005 then return color(s, "ff5050") end
  return s
end

local function tooltip(owner, lines)
  GameTooltip:SetOwner(owner, "ANCHOR_TOP")
  for i, l in ipairs(lines) do
    if i == 1 then GameTooltip:AddLine(l, 1, 1, 1, true) else GameTooltip:AddLine(l, 0.8, 0.8, 0.8, true) end
  end
  GameTooltip:Show()
end

local function button(parent, label, w, x, y, tip, onClick)
  local b = CreateFrame("Button", nil, parent, "UIPanelButtonTemplate")
  b:SetSize(w, 22); b:SetPoint("TOPLEFT", x, y); b:SetText(label)
  b:SetScript("OnClick", ns.safe(onClick))
  if tip then
    b:SetScript("OnEnter", function(self) tooltip(self, type(tip) == "table" and tip or { tip }) end)
    b:SetScript("OnLeave", function() GameTooltip:Hide() end)
  end
  return b
end

-- a button that cycles through options; right click goes back
local function cycler(parent, w, x, y, prefix, options, get, set)
  local b = CreateFrame("Button", nil, parent, "UIPanelButtonTemplate")
  b:SetSize(w, 22); b:SetPoint("TOPLEFT", x, y)
  if b.RegisterForClicks then b:RegisterForClicks("LeftButtonUp", "RightButtonUp") end
  local function label()
    local cur = get()
    for _, o in ipairs(options) do if o[1] == cur then return o[2] end end
    return options[1][2]
  end
  b.update = function() b:SetText(prefix .. label()) end
  b:SetScript("OnClick", ns.safe(function(_, mouse)
    local cur, idx = get(), 1
    for i, o in ipairs(options) do if o[1] == cur then idx = i end end
    idx = idx + (mouse == "RightButton" and -1 or 1)
    if idx > #options then idx = 1 elseif idx < 1 then idx = #options end
    set(options[idx][1]); b.update(); ns.ui.refresh()
  end))
  b:SetScript("OnEnter", function(self) tooltip(self, { "Klik = dalsi, pravy klik = predchozi" }) end)
  b:SetScript("OnLeave", function() GameTooltip:Hide() end)
  b.update()
  return b
end

local function searchBox(parent, x, y, w)
  local l = parent:CreateFontString(nil, "OVERLAY", "GameFontNormalSmall")
  l:SetPoint("TOPLEFT", x, y - 6); l:SetText("Hledat:")
  local e = CreateFrame("EditBox", nil, parent, "InputBoxTemplate")
  e:SetSize(w, 20); e:SetPoint("TOPLEFT", x + 48, y - 1); e:SetAutoFocus(false)
  e:SetScript("OnTextChanged", ns.safe(function() ns.ui.refresh() end))
  e:SetScript("OnEscapePressed", function(self) self:ClearFocus() end)
  e:SetScript("OnEnterPressed", function(self) self:ClearFocus() end)
  e.query = function() return text(e:GetText()):lower() end
  return e
end

-- a list with column headers and mouse-wheel scrolling that follows the window size:
-- cols = { {key, width at the default size, header, justify, flex} }; a wider window widens
-- every column, a narrower one shrinks only the flex column (item name); a taller one adds rows
local function makeList(parent, cols, onRow, onEnter)
  local list = { rows = {}, data = {}, offset = 0, n = 0, heads = {}, widths = {} }
  for i, c in ipairs(cols) do
    local h = parent:CreateFontString(nil, "OVERLAY", "GameFontNormalSmall")
    h:SetJustifyH(c[4] or "RIGHT"); h:SetText(c[3])
    list.heads[i] = h
  end
  local function newRow(i)
    local row = CreateFrame("Button", nil, parent)
    row:SetPoint("TOPLEFT", 12, LIST_TOP - (i - 1) * ROW_H)
    row:SetHighlightTexture("Interface\\QuestFrame\\UI-QuestTitleHighlight", "ADD")
    for _, c in ipairs(cols) do
      local t = row:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
      t:SetJustifyH(c[4] or "RIGHT")
      t:SetWordWrap(false)
      row[c[1]] = t
    end
    row:SetScript("OnClick", ns.safe(function(self) if self.r then onRow(self.r) end end))
    row:SetScript("OnEnter", ns.safe(function(self) if self.r then onEnter(self, self.r) end end))
    row:SetScript("OnLeave", function() GameTooltip:Hide() end)
    return row
  end
  local function placeRow(row)
    local x = 2
    for i, c in ipairs(cols) do
      local t = row[c[1]]
      t:ClearAllPoints(); t:SetPoint("LEFT", x, 0); t:SetWidth(list.widths[i] - 6)
      x = x + list.widths[i]
    end
    row:SetSize(x + 2, ROW_H)
  end
  -- extraW = window width minus the default width, n = number of visible rows
  function list:layout(extraW, n)
    local base = 0
    for _, c in ipairs(cols) do base = base + c[2] end
    local scale = extraW > 0 and (base + extraW) / base or 1
    local x = 14
    for i, c in ipairs(cols) do
      local w = math.floor(c[2] * scale)
      if extraW < 0 and c[5] then w = math.max(FLEX_MIN, c[2] + extraW) end
      self.widths[i] = w
      local h = self.heads[i]
      h:ClearAllPoints(); h:SetPoint("TOPLEFT", x, LIST_TOP + 16); h:SetWidth(w)
      x = x + w
    end
    for i = 1, n do
      self.rows[i] = self.rows[i] or newRow(i)
      placeRow(self.rows[i])
    end
    for i = n + 1, #self.rows do self.rows[i].r = nil; self.rows[i]:Hide() end
    self.n = n
  end
  function list:render(data, fill)
    self.data = data
    self.offset = math.max(0, math.min(self.offset, #data - self.n))
    for i = 1, self.n do
      local row, r = self.rows[i], data[i + self.offset]
      if r then row.r = r; fill(row, r); row:Show() else row.r = nil; row:Hide() end
    end
  end
  return list
end

-- ------------------------------------------------------------------ detail panel

local function selectItem(id)
  U.selected = id
  ns.selectedId = id
  if not ui then return end
  local d = ui.detail
  local _, link = ns.GetInfo(id)
  d.title:SetText(link or ns.itemName(id))
  d.body:SetText(ns.detail(id, U.house or ns.currentHouse()))
  d.search:Show()
end

local function itemTooltip(owner, id, extra)
  GameTooltip:SetOwner(owner, "ANCHOR_RIGHT")
  GameTooltip:SetItemByID(id)
  for _, l in ipairs(extra or {}) do GameTooltip:AddLine(l, 1, 1, 1, true) end
  GameTooltip:AddLine("Klik = detail vpravo + vyhledat v aukci", 0.6, 0.6, 0.6)
  GameTooltip:Show()
end

-- ------------------------------------------------------------------ opportunities tab

local TYPES = { { "all", "Vse" }, { "vendor", "Vendor snipy" }, { "deal", "Pod trhem" }, { "arb", "Mezi aukcemi" } }

local function groupOptions(withAll, withMats)
  local o = {}
  if withAll then o[#o + 1] = { "all", "Vse" } end
  if withMats then o[#o + 1] = { "mats", "Jen suroviny" } end
  for _, g in ipairs(ns.GROUPS) do o[#o + 1] = g end
  return o
end

local function oppFiltered()
  local s, q = st(), U.oppSearch and U.oppSearch.query() or ""
  local out = {}
  for _, r in ipairs(ns.results) do
    local ok = true
    if s.oppType == "vendor" then ok = r.kind == "Vendor"
    elseif s.oppType == "deal" then ok = r.kind == "Pod trhem"
    elseif s.oppType == "arb" then ok = r.arb == true end
    if ok and s.oppGroup == "mats" then ok = r.group ~= nil
    elseif ok and s.oppGroup ~= "all" then ok = r.group == s.oppGroup end
    if ok and q ~= "" then ok = (r.name or ns.itemName(r.id)):lower():find(q, 1, true) ~= nil end
    if ok then out[#out + 1] = r end
  end
  return out
end

local function buildOpp(f)
  local p = CreateFrame("Frame", nil, f)
  p:SetAllPoints()
  local s = st()
  cycler(p, 150, 12, -84, "Typ: ", TYPES, function() return st().oppType end, function(v) st().oppType = v end)
  cycler(p, 190, 166, -84, "Skupina: ", groupOptions(true, true),
         function() return st().oppGroup end, function(v) st().oppGroup = v end)
  U.oppSearch = searchBox(p, 370, -84, 150)

  local cols = { { "kind", 82, "Typ", "LEFT" }, { "item", 175, "Item", "LEFT", true }, { "qty", 60, "Kusu" } }
  for _, h in ipairs(ns.houses()) do cols[#cols + 1] = { "p_" .. h, 78, ns.HOUSE_CZ[h] or h } end
  cols[#cols + 1] = { "med", 78, "Median 7d" }
  cols[#cols + 1] = { "sell", 78, "Prodej za" }
  cols[#cols + 1] = { "unit", 72, "Zisk/ks" }
  cols[#cols + 1] = { "profit", 88, "Zisk celkem" }
  cols[#cols + 1] = { "daily", 52, "ks/den" }
  U.oppCols = cols
  U.opp = makeList(p, cols,
    function(r) ns.selectedRow = r; ns.searchFor(r.id, r.name); selectItem(r.id) end,
    function(row, r)
      local extra = { r.note }
      if r.clicks and not r.listed then
        extra[#extra + 1] = string.format("%d nakupu (kliknuti), prumerne %s zisku na nakup", r.clicks,
                                          ns.money(r.profit / math.max(1, r.clicks)))
      end
      if r.listed and not r.depth then
        extra[#extra + 1] = "Souhrnny scan zna jen nejnizsi cenu (vystaveno celkem " .. r.listed .. " ks)."
        extra[#extra + 1] = "Klikni: item se otevre v aukci, addon nacte vsechny nabidky a spocita zisk celkem."
      elseif r.depth then
        extra[#extra + 1] = "Vsechny nabidky nactene z aukce: koupit " .. r.qty .. " ks za " .. ns.money(r.cost)
      end
      extra[#extra + 1] = "Zisk = prodej x (1 - cut) - deposit x sance, ze se neproda - nakupni cena"
      itemTooltip(row, r.id, extra)
    end)
  return p
end

local function fillOpp(row, r)
  row.kind:SetText(r.kind)
  row.item:SetText(r.link or r.name or ns.itemName(r.id))
  -- summary scan: "1/40" = profit counted for 1 piece, 40 listed in total
  local partial = r.listed and not r.depth
  row.qty:SetText(r.listed and (r.qty .. "/" .. r.listed) or r.qty)
  for _, h in ipairs(ns.houses()) do
    local cell, price = row["p_" .. h], r.prices and r.prices[h]
    if cell then
      local s = price and ns.money(price) or "-"
      if h == U.house then s = color(s, "a0ffa0")           -- where you buy (this scan)
      elseif h == r.sellAt then s = color(s, "ffd100") end  -- where you sell
      cell:SetText(s)
    end
  end
  row.med:SetText(r.med and ns.money(r.med) or "")
  row.sell:SetText(r.sell and ns.money(r.sell) or "")
  row.unit:SetText(ns.money(r.profit / math.max(1, r.qty)))
  -- summary scan: the total is unknown until the item's offers are loaded (click the row)
  row.profit:SetText(partial and color("klikni", "808080") or ns.money(r.profit))
  row.daily:SetText(r.daily and string.format("%.0f", r.daily) or "")
end

local function refreshOpp()
  local sel = ns.selectedRow
  if sel then
    for _, o in ipairs(ns.results) do
      if o.id == sel.id and o.kind == sel.kind then ns.selectedRow = o; break end
    end
  end
  local data = oppFiltered()
  U.opp:render(data, fillOpp)
  ui.rows = U.opp.rows
  local total = 0
  for _, r in ipairs(data) do total = total + r.profit end
  if #ns.results == 0 then
    ui.footer:SetText("Zatim zadny scan - klikni na 'Rychly scan' (nebo 'Z Auctionatoru' po scanu v Auctionatoru)")
  elseif ns.resultsSummary then
    ui.footer:SetText(#data .. " / " .. #ns.results .. " prilezitosti ze souhrnneho scanu (zna jen nejnizsi cenu)."
                      .. " Klik na radek nacte vsechny nabidky a spocita zisk celkem."
                      .. "  |  zelena = kupujes tady, zluta = prodavas tam")
  else
    ui.footer:SetText(#data .. " / " .. #ns.results .. " prilezitosti | zisk celkem " .. ns.money(total)
                      .. " (po cutu a depositu)  |  zelena = kupujes tady, zluta = prodavas tam")
  end
end

-- ------------------------------------------------------------------ materials tab

local SORTS = { { "signal", "Signal" }, { "dev", "Pod medianem" }, { "pred", "Predikce" }, { "daily", "Prodej/den" },
                { "name", "Nazev" } }

local function buildMats(f)
  local p = CreateFrame("Frame", nil, f)
  p:SetAllPoints()
  cycler(p, 210, 12, -84, "Skupina: ", groupOptions(true, false),
         function() return st().matGroup end, function(v) st().matGroup = v end)
  cycler(p, 170, 226, -84, "Radit: ", SORTS, function() return st().matSort end, function(v) st().matSort = v end)
  U.matSearch = searchBox(p, 400, -84, 120)

  local cols = { { "item", 165, "Surovina", "LEFT", true } }
  for _, h in ipairs(ns.houses()) do cols[#cols + 1] = { "p_" .. h, 80, ns.HOUSE_CZ[h] or h } end
  cols[#cols + 1] = { "med", 80, "Median 7d" }
  cols[#cols + 1] = { "dev", 50, "vs med." }
  cols[#cols + 1] = { "trend", 45, "24 h" }
  cols[#cols + 1] = { "pred", 55, "Predikce" }
  cols[#cols + 1] = { "daily", 45, "ks/den" }
  cols[#cols + 1] = { "signal", 65, "Signal" }
  U.mat = makeList(p, cols,
    function(r)
      ns.selectedRow = nil
      for _, o in ipairs(ns.results) do if o.id == r.id then ns.selectedRow = o; break end end
      ns.searchFor(r.id, r.name); selectItem(r.id)
    end,
    function(row, r)
      local extra = {}
      if r.predPrice then extra[#extra + 1] = "Predikce za 24 h: " .. ns.money(r.predPrice) end
      if r.listed then extra[#extra + 1] = "Vystaveno: " .. r.listed .. " ks" end
      itemTooltip(row, r.id, extra)
    end)
  return p
end

local function fillMat(row, r)
  row.item:SetText(r.name)
  for _, h in ipairs(ns.houses()) do
    local cell = row["p_" .. h]
    if cell then
      local s = r.prices[h] and ns.money(r.prices[h]) or "-"
      cell:SetText(h == U.house and color(s, "a0ffa0") or s)
    end
  end
  row.med:SetText(r.med and ns.money(r.med) or "-")
  row.dev:SetText(signed(r.dev and -r.dev, ns.pct(r.dev)))   -- cheap (negative) is good -> green
  row.trend:SetText(ns.pct(r.trend))
  row.pred:SetText(signed(r.change, ns.pct(r.change)))
  row.daily:SetText(r.daily and string.format("%.0f", r.daily) or "")
  row.signal:SetText(r.signal == "KOUPIT" and color("KOUPIT", "40ff40")
                     or r.signal == "PRODAT" and color("PRODAT", "ff5050") or "")
end

local function refreshMats()
  local s, q = st(), U.matSearch.query()
  local rows = {}
  for _, r in ipairs(ns.materials(U.house or ns.currentHouse(), s.matGroup)) do
    if q == "" or r.name:lower():find(q, 1, true) then rows[#rows + 1] = r end
  end
  local key = s.matSort
  table.sort(rows, function(a, b)
    if key == "name" then return a.name < b.name end
    local va, vb
    if key == "signal" then va, vb = math.abs(a.score or 0), math.abs(b.score or 0)
    elseif key == "dev" then va, vb = -(a.dev or 0), -(b.dev or 0)
    elseif key == "pred" then va, vb = a.change or -9, b.change or -9
    else va, vb = a.daily or 0, b.daily or 0 end
    if va ~= vb then return va > vb end
    return a.name < b.name
  end)
  U.mat:render(rows, fillMat)
  local d = ns.D()
  local info
  if not (d and d.mat) then
    info = "Data surovin zatim nejsou - prijdou s dalsi aktualizaci dat z GitHubu."
  else
    local pi = d.predInfo
    local pred = not pi and "predikce: zatim malo historie"
      or (pi.status == "ok" and string.format("predikce: model lepsi nez odhad 'beze zmeny' o %d %%", math.floor((pi.skill or 0) * 100 + 0.5))
      or "predikce: slaby model, ber s rezervou")
    info = #rows .. " surovin | ceny tady = " .. (next(ns.scanPrice) and "posledni scan" or "data z webu") .. " | " .. pred
  end
  ui.footer:SetText(info)
end

-- ------------------------------------------------------------------ settings tab

local function fmtSetting(s, v)
  if s.kind == "money" then return ns.money(v)
  elseif s.kind == "pct" then return math.floor(v * 100 + 0.5) .. " %"
  elseif s.kind == "pct0" then return math.floor(v * 100 + 0.5) .. " % medianu" end
  return tostring(v)
end

local function setOpt(key, v)
  AHTraderDB.opt[key] = v
  ns.reanalyze()
end

local function buildSettings(f)
  local p = CreateFrame("Frame", nil, f)
  p:SetAllPoints()
  local y = -90
  U.settingRows = {}
  for _, s in ipairs(ns.SETTINGS) do
    local l = p:CreateFontString(nil, "OVERLAY", "GameFontHighlight")
    l:SetPoint("TOPLEFT", 24, y - 4); l:SetWidth(250); l:SetJustifyH("LEFT"); l:SetText(s.label)
    local val = p:CreateFontString(nil, "OVERLAY", "GameFontHighlight")
    val:SetPoint("TOPLEFT", 310, y - 4); val:SetWidth(130); val:SetJustifyH("CENTER")
    local function step(dir)
      local cur, idx = ns.opt(s.key), nil
      for i, v in ipairs(s.steps) do if math.abs(v - cur) < 1e-9 then idx = i end end
      if not idx then -- value not on the list: snap to the nearest step in that direction
        idx = dir > 0 and #s.steps or 1
        for i, v in ipairs(s.steps) do
          if dir > 0 and v > cur then idx = i; break end
          if dir < 0 and v < cur then idx = i end
        end
      else
        idx = math.max(1, math.min(#s.steps, idx + dir))
      end
      setOpt(s.key, s.steps[idx])
    end
    button(p, "-", 26, 280, y, nil, function() step(-1) end)
    button(p, "+", 26, 444, y, nil, function() step(1) end)
    U.settingRows[#U.settingRows + 1] = { s = s, val = val }
    y = y - 28
  end

  y = y - 10
  local toggles = {
    { "Okno se otevre samo po scanu", function() return AHTraderDB.popup end,
      function() AHTraderDB.popup = not AHTraderDB.popup end },
    { "Zbrane a brneni v obchodech pod trhem / mezi aukcemi", function() return AHTraderDB.gear end,
      function() AHTraderDB.gear = not AHTraderDB.gear; ns.reanalyze() end },
    { "Enter v aukci = tlacitko Buy / Potvrdit (chat pak otevres pres /)", function() return AHTraderDB.enterBuy ~= false end,
      function() AHTraderDB.enterBuy = AHTraderDB.enterBuy == false; ns.buy.applyEnter() end },
  }
  -- only houses that some arbitrage route sells to (config.toml arb_routes, e.g. Blackwater -> Alliance)
  for _, h in ipairs(ns.houses()) do
    if ns.arbTarget(h) then
      toggles[#toggles + 1] = { "Arbitraz: prodavat na " .. (ns.HOUSE_CZ[h] or h), function() return ns.arbEnabled(h) end,
        function() AHTraderDB.arbOff[h] = ns.arbEnabled(h) or nil; ns.reanalyze() end }
    end
  end
  U.toggles = {}
  for _, t in ipairs(toggles) do
    local b = button(p, "", 60, 24, y, nil, function() t[3](); ns.ui.refresh() end)
    local l = p:CreateFontString(nil, "OVERLAY", "GameFontHighlight")
    l:SetPoint("LEFT", b, "RIGHT", 10, 0); l:SetText(t[1])
    U.toggles[#U.toggles + 1] = { b = b, get = t[2] }
    y = y - 28
  end
  button(p, "Vychozi nastaveni", 150, 24, y - 10, "Vrati vsechna nastaveni na hodnoty z config.toml", function()
    AHTraderDB.opt = {}; AHTraderDB.arbOff = {}; AHTraderDB.gear = nil; AHTraderDB.popup = true
    ns.reanalyze(); ns.ui.refresh()
  end)

  local help = p:CreateFontString(nil, "OVERLAY", "GameFontNormalSmall")
  help:SetPoint("TOPLEFT", 560, -90); help:SetWidth(380); help:SetJustifyH("LEFT")
  help:SetText("Zmena se hned projevi na poslednim scanu.\n\n"
    .. "Pod trhem a arbitraz se ukazi jen u zbozi, ktere se opravdu prodava: aspon 'min. prodej za den' "
    .. "a na trhu ne vic, nez se proda za 'max. zasoba' dni.\n\n"
    .. "Zisk = prodej x (1 - cut) - nakup - deposit x sance, ze se neproda. Cut 5 % frakcni aukce, "
    .. "15 % Blackwater. Deposit = vendor cena x sazba (neovereno pro Forever).\n\n"
    .. "Signal u surovin = o kolik je cena pod 7dennim medianem + ocekavana zmena podle predikce. "
    .. "Medianu, predikce a nejlepsi casy pocita wow-ah-trader na GitHubu, sem prijdou s daty.")
  return p
end

local function refreshSettings()
  for _, r in ipairs(U.settingRows) do r.val:SetText(fmtSetting(r.s, ns.opt(r.s.key))) end
  for _, t in ipairs(U.toggles) do t.b:SetText(t.get() and "ANO" or "NE") end
  ui.footer:SetText(ns.dataInfo())
end

-- ------------------------------------------------------------------ window

local function setTab(tab)
  U.tab = tab
  st().tab = tab
  for name, panel in pairs(U.panels) do
    if name == tab then panel:Show() else panel:Hide() end
    local b = U.tabButtons[name]
    if name == tab then b:Disable() else b:Enable() end
  end
  if tab == "set" then ui.detail:Hide() else ui.detail:Show() end
  ns.ui.refresh()
end

-- lists follow the window size (called on every size change)
local function relayout()
  if not ui then return end
  local n = math.max(5, math.floor((U.h + LIST_TOP - LIST_BOTTOM) / ROW_H))
  U.opp:layout(U.w - W0, n)
  U.mat:layout(U.w - W0, n)
end

local function buildUI()
  if ui then return ui end
  -- fall back to a plain frame if this client lacks the template
  local okT, f = pcall(CreateFrame, "Frame", "AHTraderFrame", UIParent, "BasicFrameTemplateWithInset")
  if not okT or not f then
    f = CreateFrame("Frame", "AHTraderFrame", UIParent, BackdropTemplateMixin and "BackdropTemplate" or nil)
    local bg = f:CreateTexture(nil, "BACKGROUND")
    bg:SetAllPoints(); bg:SetColorTexture(0, 0, 0, 0.85)
    local close = CreateFrame("Button", nil, f, "UIPanelCloseButton")
    close:SetPoint("TOPRIGHT", 2, 2)
  end
  ui = f
  local s = st()
  U.w = math.max(MIN_W, math.min(MAX_W, num(s.w, W0)))
  U.h = math.max(MIN_H, math.min(MAX_H, num(s.h, H0)))
  f:SetSize(U.w, U.h)
  f:SetPoint("CENTER", 0, 30)
  -- DIALOG + toplevel: stay above the (possibly skinned) auction house window
  f:SetFrameStrata("DIALOG")
  f:SetToplevel(true)
  f:SetClampedToScreen(true)
  f:SetMovable(true); f:EnableMouse(true); f:RegisterForDrag("LeftButton")
  f:SetScript("OnDragStart", f.StartMoving); f:SetScript("OnDragStop", f.StopMovingOrSizing)
  f.TitleText = f.TitleText or f:CreateFontString(nil, "OVERLAY", "GameFontHighlight")
  f.TitleText:SetPoint("TOP", 0, -5)
  tinsert(UISpecialFrames, "AHTraderFrame")

  button(f, "Rychly scan", 105, 12, -28,
    { "Rychly scan", "Souhrn cele aukce (nejnizsi cena za item) jako v Auctionatoru. Bez limitu, trva asi minutu." },
    function() ns.AHT:QuickScan() end)
  button(f, "Scan vse", 105, 120, -28,
    { "Scan vse", "Rychly scan a pak nacteni vsech nabidek u 40 nejlepsich prilezitosti - presne kusy a zisk celkem. Trva 1-2 minuty." },
    function() ns.AHT:QuickScan(true) end)
  button(f, "Z Auctionatoru", 105, 228, -28,
    { "Z Auctionatoru", "Vyhodnoti posledni scan udelany v Auctionatoru (dokud je aukce otevrena)." },
    function() ns.AHT:FromAuctionator() end)
  f.status = f:CreateFontString(nil, "OVERLAY", "GameFontNormalSmall")
  f.status:SetPoint("TOPRIGHT", -16, -33); f.status:SetWidth(420); f.status:SetJustifyH("RIGHT")

  U.tabButtons = {
    opp = button(f, "Prilezitosti", 120, 12, -56, nil, function() setTab("opp") end),
    mat = button(f, "Suroviny", 120, 136, -56, nil, function() setTab("mat") end),
    set = button(f, "Nastaveni", 120, 260, -56, nil, function() setTab("set") end),
  }
  U.panels = { opp = buildOpp(f), mat = buildMats(f), set = buildSettings(f) }
  ui.rows = U.opp.rows

  -- detail panel (right, stretches with the window height)
  local d = CreateFrame("Frame", nil, f)
  d:SetPoint("TOPRIGHT", -14, -84); d:SetPoint("BOTTOMRIGHT", -14, 36); d:SetWidth(DETAIL_W)
  d.bg = d:CreateTexture(nil, "BACKGROUND")
  d.bg:SetAllPoints(); d.bg:SetColorTexture(1, 1, 1, 0.04)
  d.title = d:CreateFontString(nil, "OVERLAY", "GameFontNormal")
  d.title:SetPoint("TOPLEFT", 8, -8); d.title:SetWidth(DETAIL_W - 16); d.title:SetJustifyH("LEFT")
  d.title:SetText("Detail itemu")
  d.body = d:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
  d.body:SetPoint("TOPLEFT", 8, -30); d.body:SetWidth(DETAIL_W - 16); d.body:SetJustifyH("LEFT")
  d.body:SetText("Klikni na radek v seznamu.")
  -- buttons sit at the bottom of the panel
  local function atBottom(b, y) b:ClearAllPoints(); b:SetPoint("BOTTOMLEFT", 8, y); return b end
  d.search = atBottom(button(d, "Hledat v aukci", 120, 8, 0, nil, function()
    if U.selected then ns.searchFor(U.selected) end
  end), 18)
  d.search:Hide()
  d.buy = button(d, "Koupit (klavesa)", DETAIL_W - 16, 8, 0,
    { "Rychly nakup", "Koupi vybranou prilezitost, jen za cenu, ktera se jeste vyplati.",
      "Suroviny: 1. zmacknuti = zjistit cenu, 2. = potvrdit.",
      "Ostatni itemy: kazde zmacknuti = 1 aukce.",
      "Klavesu nastavis v Esc > Key Bindings > AddOns > AH Trader." },
    function() ns.buy.press() end)
  atBottom(d.buy, 44)
  d.watch = button(d, "Hlidat (pipne)", DETAIL_W - 16, 8, 0,
    { "Hlidat", "Addon item hleda dokola (jak casto server dovoli) a pipne, kdyz se objevi pod limitem:",
      "u radku z Prilezitosti jeho limit, jinak vendor cena.",
      "Pak Enter = zjistit cenu, Enter = koupit. Nic nekupuje sam.",
      "Vypne se kliknutim nebo zavrenim aukce." },
    function() ns.buy.toggleWatch() end)
  atBottom(d.watch, 70)
  f.detail = d

  -- mouse wheel scrolls the list of the visible tab
  f:EnableMouseWheel(true)
  f:SetScript("OnMouseWheel", ns.safe(function(_, delta)
    local list = (U.tab == "mat" and U.mat) or (U.tab == "opp" and U.opp) or nil
    if list then list.offset = list.offset - delta * 3; ns.ui.refresh() end
  end))

  f.footer = f:CreateFontString(nil, "OVERLAY", "GameFontNormalSmall")
  f.footer:SetPoint("BOTTOMLEFT", 14, 12); f.footer:SetPoint("BOTTOMRIGHT", -26, 12)
  f.footer:SetJustifyH("LEFT")

  -- resizing: drag the grip in the bottom right corner, right click = default size
  f:SetResizable(true)
  if f.SetResizeBounds then
    f:SetResizeBounds(MIN_W, MIN_H, MAX_W, MAX_H)
  elseif f.SetMinResize then
    f:SetMinResize(MIN_W, MIN_H)
    if f.SetMaxResize then f:SetMaxResize(MAX_W, MAX_H) end
  end
  local grip = CreateFrame("Button", nil, f)
  grip:SetSize(16, 16); grip:SetPoint("BOTTOMRIGHT", -4, 4)
  grip:SetNormalTexture("Interface\\ChatFrame\\UI-ChatIM-SizeGrabber-Up")
  grip:SetHighlightTexture("Interface\\ChatFrame\\UI-ChatIM-SizeGrabber-Highlight")
  grip:SetPushedTexture("Interface\\ChatFrame\\UI-ChatIM-SizeGrabber-Down")
  grip:SetScript("OnMouseDown", function(_, b) if b == "LeftButton" then f:StartSizing("BOTTOMRIGHT") end end)
  grip:SetScript("OnMouseUp", ns.safe(function(_, b)
    f:StopMovingOrSizing()
    if b == "RightButton" then f:SetSize(W0, H0) end
  end))
  grip:SetScript("OnEnter", function(self) tooltip(self, { "Velikost okna", "Tahni = zmenit velikost, pravy klik = vychozi" }) end)
  grip:SetScript("OnLeave", function() GameTooltip:Hide() end)
  f:SetScript("OnSizeChanged", ns.safe(function(_, w, h)
    U.w, U.h = num(w, U.w), num(h, U.h)
    local s = st(); s.w, s.h = math.floor(U.w + 0.5), math.floor(U.h + 0.5)
    relayout(); ns.ui.refresh()
  end))
  relayout()
  f:Hide()
  setTab(st().tab or "opp")
  return f
end

-- ------------------------------------------------------------------ hooks for the core

ns.ui = ns.ui or {}

function ns.ui.refresh()
  if not ui then return end
  if U.tab == "opp" then refreshOpp() elseif U.tab == "mat" then refreshMats() else refreshSettings() end
  if U.selected and U.tab ~= "set" then selectItem(U.selected) end
end

function ns.ui.show(house, tab)
  buildUI()
  U.house = house or ns.currentHouse()
  ui.TitleText:SetText("AH Trader - " .. (ns.HOUSE_CZ[U.house] or U.house))
  ui.status:SetText(ns.dataInfo())
  if tab and tab ~= U.tab then setTab(tab) else ns.ui.refresh() end
  ui:Show()
  ui:Raise()
end

function ns.ui.hide() if ui then ui:Hide() end end
function ns.ui.isShown() return ui ~= nil and ui:IsShown() end
function ns.ui.status(s) if ui then ui.status:SetText(s) end end
function ns.ui.buyLabel(s) if ui then ui.detail.buy:SetText(s) end end
function ns.ui.watchLabel(s) if ui then ui.detail.watch:SetText(s) end end
