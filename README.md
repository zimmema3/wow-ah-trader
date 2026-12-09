# AH Trader – WoW Forever (EU)

Analýza aukce pro obchodování: **co koupit, kde a kdy prodat**.
Data se jen čtou a nakupuje i prodává se ručně.

**Dashboard:** https://zimmema3.github.io/wow-ah-trader/

## Jak to funguje

Všechno běží samo na GitHubu, hra ani PC nemusí být zapnuté.

1. **GitHub Actions** každých 30 min stáhne přes oficiální Blizzard API aukce WoW: Forever
   pro ruleset **PvP** (Aliance 110, Horda 113, Blackwater 116), běžné aukce i commodities.
   Na dashboardu se aukce vybírají nahoře, výchozí jsou Aliance a Blackwater.
   Nová data jsou zhruba jednou za hodinu.
2. Spočítá souhrn za item a hodinu a uloží ho na větev `data`.
3. Doplní názvy a vendor ceny a přestaví dashboard.

Forever API Blizzard oficiálně nedokumentuje. Používá namespace `dynamic-forever-eu`
a endpoint `/data/wow/ruleset/{id}/auctions/{house}` (ověřeno 5. 12. 2026).
Jiný ruleset nastavíš v `config.toml`: `ruleset_id` a ID aukcí v `[houses]`.

**Záloha, kdyby API přestalo fungovat:** `[source] mode = "addon"` a na herním PC
`start_watcher.bat`, který importuje scany z Auctionatoru (viz níže).

## Co dashboard ukazuje

- **Vendor snipe:** item je na aukci levnější, než kolik za něj dá NPC.
- **Nákup:** cena je výrazně pod 7denním mediánem.
- **Prodej:** cena je výrazně nad mediánem, dobrá chvíle vystavit.
- **Arbitráž:** koupit na Blackwater a prodat na Alianci (po 5% cutu). Opačně se to nenabízí, protože
  Blackwater je nelikvidní a dražší. Trasy nastavíš v `config.toml` (`arb_routes`), platí i pro addon.
- **Časy:** kdy je trh levný a kdy drahý (den × hodina).
  S daty z Auctionatoru je to jen tak přesné, jak často a v jakou dobu skenuješ.
- **Predikce:** ML model (gradient boosting) na ceny surovin.
  Ukáže se, až je dost dat, a zároveň ukazuje, jestli je lepší než odhad „beze změny“.
- **Auctionator:** shopping listy k importu.

Zisk = prodej × (1 − cut) − nákup − deposit × (1 − šance na prodej).
Cut je 5 % na frakční aukci a 15 % na Blackwater.

## Addon do hry (AH Trader)

Po celém scanu aukce sám otevře okno s příležitostmi: vendor snipy, nákupy pod 7denním
mediánem a arbitráž z Blackwater na Alianci. Kliknutím na řádek se item vyhledá v aukci. Nic nekupuje sám.

**Instalace na herním PC** (PowerShell, jednou):
```
irm https://zimmema3.github.io/wow-ah-trader/addon/install.ps1 | iex
```
Skript najde složku hry (`World of Warcraft\_forever_` apod.), nakopíruje addon do
`Interface\AddOns\AHTrader` a založí ve Windows úlohu „AHTrader update“, která každých 30 min
stáhne čerstvá data. Hra je načte při přihlášení nebo `/reload`.
Když složku nenajde: `& ([scriptblock]::Create((irm https://zimmema3.github.io/wow-ah-trader/addon/install.ps1))) -WowPath "D:\...\World of Warcraft\_forever_"`.
Odinstalace úlohy: stejně s `-Uninstall`.

**Ve hře:** u aukce tlačítko **AH Trader**, v okně tři tlačítka:
- **Rychlý scan**: souhrn celé aukce (nejnižší cena a počet kusů za item) stejně jako Auctionator, bez limitu.
  Souhrn zná jen nejnižší cenu, takže zisk je nejdřív za 1 kus (sloupec Kusů ukazuje např. `1/40`).
  Klikem na řádek se item otevře v aukci, addon načte všechny jeho nabídky a spočítá, kolik kusů
  se vyplatí koupit a jaký je zisk celkem proti mediánu.
- **Scan vše**: rychlý scan a pak načtení všech nabídek u 40 nejlepších příležitostí (stejné hledání,
  jaké dělá Auctionator pro shopping listy), takže kusy a zisk celkem jsou přesné. Trvá 1–2 minuty.
  Skutečný celý scan (`/aht full`, ReplicateItems) servery WoW Forever nejspíš neobsluhují.
- **Z Auctionatoru**: vyhodnotí poslední scan z Auctionatoru (okno se po něm otevře i samo).

Záložky okna:
- **Příležitosti**: filtr podle typu (vendor / pod trhem / mezi aukcemi), skupiny surovin a jména.
  Ceny na každé aukci mají vlastní sloupec (zelená = kupuješ tady, žlutá = prodáváš tam).
- **Suroviny**: byliny, látky, rudy a kameny, enchant, elementály, kůže, perly a drahokamy. Cena na
  každé aukci, 7denní medián, odchylka, změna za 24 h, predikce na 24 h, prodej za den a signál
  KOUPIT/PRODAT. Mediány, predikce a nejlepší časy počítá GitHub (`report`), addon je jen zobrazí.
- **Nastavení**: minimální zisky (i za jeden nákup, ať se neklikají aukce kvůli pár měďákům),
  práh „pod trhem“, prodejnost, zbraně a brnění, na které aukce prodávat.
- **Detail itemu** vpravo: ceny a prodeje na všech aukcích, predikce, nejlevnější a nejdražší čas.

Velikost okna se mění tažením za úchyt vpravo dole: přibudou řádky a sloupce se roztáhnou.
Addon si velikost pamatuje, pravý klik na úchyt ji vrátí na výchozí.

**Rychlý nákup** (tlačítko v detailu nebo klávesa z *Esc > Key Bindings > AddOns > AH Trader*):
kupuje vybranou příležitost jen za cenu, která se ještě vyplatí (limit z výpočtu).
U surovin první stisk zjistí cenu N kusů a druhý ji potvrdí; když mezitím cena stoupne, nákup se zruší.
U ostatních itemů koupí každý stisk jednu aukci.

**Hlídat** (tlačítko v detailu): addon vybraný item hledá dokola, jak často server dovolí, a pípne,
když se objeví pod limitem (limit řádku z Příležitostí, jinak vendor cena). Pak Enter = cena, Enter = koupit.
Nic nekupuje sám. Vypne se kliknutím nebo zavřením aukce.

**Enter v okně aukce** (dokud je aukce otevřená): klikne na viditelné tlačítko Buy Now / potvrzení
v původním okně aukce. U surovin první Enter otevře potvrzení s cenou, druhý potvrdí. Vypíná se
v Nastavení; chat se při otevřené aukci otevře přes `/`.

Addon nic nekupuje sám, každý nákup je tvoje zmáčknutí klávesy nebo kliknutí (hra to jinak ani nedovolí).

Nahoře jsou vendor snipy, pak ostatní podle zisku. Nic pod 1s se neukazuje. Sloupce: Nákup/ks (tady),
Prodej/ks (NPC, medián nebo cena na druhé aukci), Prodej/den, Zisk po cutu a depositu (deposit ×
šance, že se neprodá). Nákup pod trhem a arbitráž jen u zboží, které se opravdu prodává: na cílové
aukci nesmí být vystaveno víc, než se tam prodá za 3 dny. Zbraně a brnění jsou z nich vynechané,
protože u nich odhad prodejů nefunguje (`/aht gear` je zapne).
Příkazy: `/aht`, `/aht scan` (= Scan vše), `/aht quick`, `/aht full`, `/aht popup`, `/aht snipe 100` (min. zisk snipu v měďácích), `/aht info`.

Zdroj je ve složce `wow_addon/`; data `AHTrader_Data.lua` generuje `report`.

## Záloha: import z Auctionatoru (jen když nejde API)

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
  `[houses] active`: které aukce sbírat, `shown`: které jsou na dashboardu zaškrtnuté na začátku.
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
