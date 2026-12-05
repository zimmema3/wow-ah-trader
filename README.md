# AH Trader – WoW Forever (EU)

Analýza aukce pro obchodování: **co koupit, kde a kdy prodat**.
Data se jen čtou a nakupuje i prodává se ručně.

**Dashboard:** https://zimmema3.github.io/wow-ah-trader/

## Jak to funguje

1. Ve hře pustíš v **Auctionatoru full scan** a dáš `/reload` nebo se odhlásíš.
2. **Watcher** na herním PC si všimne, že se změnil `Auctionator.lua`. Ceny načte a pushne je na GitHub (větev `data`).
   Při prvním importu převezme i historii, kterou má Auctionator uloženou (cca 3 týdny po dnech).
3. **GitHub Actions** (každých 30 min) doplní z oficiálního Blizzard API názvy itemů a vendor ceny a přestaví dashboard.

Skenuj na **všech aukcích, které chceš sledovat**:
- alianční aukce (Stormwind, Ironforge, Darnassus),
- **Blackwater** (Booty Bay, Gadgetzan, Everlook),
- hordská aukce, pokud máš hordský alt.

Auctionator ukládá každou aukci zvlášť a watcher je pozná podle názvu (Alliance, Horde, Neutral).

> Proč ne rovnou API? Blizzard API pro Forever žádný namespace nemá. U Classic realmů vrací
> jen seznam aukcí, ale samotné aukce s cenami vrací 404 (ověřeno 5. 12. 2026).
> Kdyby to Blizzard zapnul, stačí v `config.toml` nastavit `[source] mode = "api"`
> a sběr poběží sám každou hodinu.

## Co dashboard ukazuje

- **Vendor snipe:** item je na aukci levnější, než kolik za něj dá NPC.
- **Nákup:** cena je výrazně pod 7denním mediánem.
- **Prodej:** cena je výrazně nad mediánem, dobrá chvíle vystavit.
- **Arbitráž:** rozdíl cen mezi Aliancí, Blackwater a Hordou. Trasy přes Hordu jsou označené „horda alt“.
- **Časy:** kdy je trh levný a kdy drahý (den × hodina).
  S daty z Auctionatoru je to jen tak přesné, jak často a v jakou dobu skenuješ.
- **Predikce:** ML model (gradient boosting) na ceny surovin.
  Ukáže se, až je dost dat, a zároveň ukazuje, jestli je lepší než odhad „beze změny“.
- **Auctionator:** shopping listy k importu.

Zisk = prodej × (1 − cut) − nákup − deposit × (1 − šance na prodej).
Cut je 5 % na frakční aukci a 15 % na Blackwater.

## Instalace na herním PC

1. Nainstaluj **Python 3.12+** (https://www.python.org/downloads/, při instalaci zaškrtni *Add python.exe to PATH*)
   a **Git** (https://git-scm.com/download/win).
2. V příkazové řádce:
   ```
   git clone https://github.com/zimmema3/wow-ah-trader.git
   cd wow-ah-trader
   pip install -r requirements.txt
   python -m ahtrader inspect
   ```
   `inspect` najde `Auctionator.lua` a vypíše, jaké aukce a kolik itemů v něm jsou.
   Když ho nenajde, doplň v `config.toml` do `[addon] wow_path` složku hry, například
   `C:/Program Files (x86)/World of Warcraft/_classic_era_`.
3. Spusť **`start_watcher.bat`** (dvojklik). Při prvním pushi se Git zeptá na přihlášení ke GitHubu.
   Watcher nech běžet, zatímco hraješ.
   Aby se spouštěl sám: zástupce na `start_watcher.bat` dej do složky `shell:startup`.

Jednorázový import bez watcheru: `python -m ahtrader import`.

## API klíče

Jsou uložené jen jako GitHub Secrets (`BLIZZARD_CLIENT_ID`, `BLIZZARD_CLIENT_SECRET`) a používají je jen Actions.
Na herním PC je nepotřebuješ. Pro lokální spouštění příkazů `items` a `discover` je dej do `.env`
(vzor je v `.env.example`). **Nikdy je necommituj.**

## Ladění

- `[strategy]` v `config.toml`: prahy (`min_roi`, `deal_threshold`, `min_daily_sold` …),
  a `has_horde_alt = true`, až budeš mít hordskou postavu.
- `deposit_rate`: neověřené. Porovnej se zálohou, kterou ukáže hra při vystavení.
- Auctionator neukládá prodeje. Obrat se proto odhaduje jako 25 % nabízeného množství za den.

## Příkazy

```
python -m ahtrader inspect     # struktura Auctionator.lua
python -m ahtrader import      # jednorázový import + push
python -m ahtrader watch       # sleduj soubor, importuj a pushuj po každém /reload
python -m ahtrader items       # názvy + vendor ceny z API (běží v Actions)
python -m ahtrader report      # dashboard do ./site
python -m ahtrader discover    # otestuj Blizzard API (namespace, realmy, aukce)
python -m ahtrader --store demo_store demo   # simulovaná data
python -m pytest -q
```

## Data (větev `data`)

| Cesta | Obsah |
|---|---|
| `hourly/YYYY/MM/DD/HH.csv.gz` | ceny za item a aukci v daném čase (min, tržní, medián, kusy) |
| `daily/YYYY-MM.csv.gz` | denní souhrny starších dat |
| `items.csv` | názvy itemů a vendor ceny |

Workflow **compact** jednou týdně sloučí stará hodinová data na denní a zkrátí historii větve `data`.

## Pravidla

- Jen čtení dat (scan v Auctionatoru, oficiální API).
- Žádní boti ani automatické nákupy.
- Gold se neprodává za skutečné peníze.
