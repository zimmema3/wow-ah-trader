# AH Trader – WoW Forever (EU)

Automatická analýza aukce pro obchodování: **co koupit, kde a kdy prodat**.
Jen čte data přes oficiální Blizzard API, nakupuje a prodává se ručně.

- **Data:** GitHub Actions každou hodinu stáhne snapshot aukcí Aliance, Hordy a Blackwater.
  Ukládá souhrn za item a hodinu na větev `data` a nic se neinstaluje ani nehraje.
- **Vendor snipe:** aukce levnější, než kolik za item dá NPC.
- **Nákup:** item je výrazně pod svým 7denním mediánem.
- **Prodej:** cena je teď výrazně nad mediánem.
- **Arbitráž:** rozdíly mezi aukcemi. Trasy přes Hordu jsou označené, protože potřebují hordský alt.
- **Časy:** heatmapa den × hodina, kdy je trh levný a kdy drahý.
- **Predikce:** ML model (gradient boosting) na ceny surovin za 24 h.
  Zobrazí se až po 10 dnech dat a poctivě ukazuje, jestli je lepší než odhad „beze změny“.
- **Zisk** = prodej × (1 − cut) − nákup − deposit × (1 − šance na prodej).
  Cut je 5 % na frakční aukci a 15 % na Blackwater.
- **Výstup:** dashboard na GitHub Pages a shopping listy pro Auctionator.

## Nastavení API (jednou)

1. Na <https://develop.battle.net/access/clients> vytvoř klienta. Redirect URL může být cokoliv, třeba `http://localhost`.
2. Ulož klíče do GitHubu:
   ```
   gh secret set BLIZZARD_CLIENT_ID
   gh secret set BLIZZARD_CLIENT_SECRET
   ```
   Lokálně je dej do `.env` (vzor je v `.env.example`). **Nikam je necommituj.**
3. Spusť **Actions → discover → Run workflow**. V Summary uvidíš, které namespace a realmy API vrací,
   a ID aukcí. Podle toho uprav `config.toml` (`dynamic_namespace`, `static_namespace`,
   `connected_realm_id` / `realm_match`).
4. Spusť **Actions → collect → Run workflow**. Pak už to běží samo každou hodinu.

Dokud nejsou reálná data, dashboard ukazuje **DEMO** (simulovaný trh).

## Lokálně

```
pip install -r requirements.txt
python -m ahtrader discover                 # najde namespace / realm / aukce
python -m ahtrader collect                  # jeden snapshot do ./store
python -m ahtrader report                   # dashboard do ./site
python -m ahtrader --store demo_store demo  # simulovaná data na vyzkoušení
python -m pytest -q
```

Kdo chce data z GitHubu: `git clone -b data --depth 1 <repo> store`.

## Ladění

- **Deposit:** sazby v `config.toml` (`deposit_rate`) nejsou pro Forever ověřené.
  Porovnej je s částkou, kterou hra ukáže při vystavení, a uprav je.
- **Prahy** (`min_roi`, `deal_threshold`, `min_daily_sold` …) jsou v `[strategy]`.
- **`has_horde_alt = true`**, až budeš mít hordskou postavu.

## Data

| Cesta (větev `data`) | Obsah |
|---|---|
| `hourly/YYYY/MM/DD/HH.csv.gz` | souhrn za item a aukci: min, tržní cena, medián, kusy, odhad prodaných |
| `daily/YYYY-MM.csv.gz` | denní souhrny starších dat (po `hourly_days`) |
| `items.csv` | katalog itemů s vendor cenou |
| `latest/snipes.json` | vendor snipy z posledního snapshotu |

Workflow **compact** jednou týdně sloučí stará hodinová data na denní a historii větve `data`
zkrátí na jeden commit. Díky tomu repo neroste donekonečna.

„Prodané kusy“ jsou odhad: aukce, která zmizela a měla ještě víc než 2 h do konce, se počítá jako prodaná.
Zrušené aukce od prodaných odlišit nejde.

## Pravidla

- Jen čtení přes oficiální API.
- Žádní boti ani automatické nákupy.
- Gold se neprodává za skutečné peníze.
