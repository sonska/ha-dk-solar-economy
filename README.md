# ha-dk-solar-economy

Full historical backfill and live **Solar + Battery Economy & ROI Tracker** for **Home Assistant** in **Denmark (DK1 / DK2)**.

Built for setups with a **Kostal PLENTICORE + BYD battery** (or any solar inverter) and **Strømligning** live Danish tariffs, this toolkit:

1. **Pulls multi-year official hourly meter history** (Grid Import & Export) from [Eloverblik](https://eloverblik.dk).
2. **Pulls historical Danish electricity prices & tariffs** from [Energi Data Service](https://api.energidataservice.dk) — automatically handling the **October 2025 `Elspotprices` → 15-minute `DayAheadPrices` switch**, historical local DSO time-of-use tariffs (`DatahubPricelist`), Energinet transmission/system/PSO/feed-in tariffs, and official historical Danish *elafgift* (`EA-001` / `EA-002`).
3. **Pulls local 5-minute historical log data & lifetime counters** from a Kostal PLENTICORE inverter via `pykoplenti`, and calibrates pre-buffer years to the inverter's exact lifetime counters.
4. **Backfills Home Assistant's Long-Term Statistics (`statistics` & `statistics_short_term`)** atomically with zero-spike continuity shifting and `PRAGMA integrity_check`.
5. **Tracks live solar savings, fixed monthly subscriptions, and payback/ROI** across **Daily, Monthly, Quarterly (Q1–Q4), Yearly, and Lifetime** views in a dedicated **Solcelleøkonomi** Lovelace dashboard.

---

## Financial Math (Why It's Exact)

Home Assistant's built-in Energy Dashboard tracks *grid spend* and *export earnings*, but does **not** track the avoided cost of self-consuming your own solar/battery energy or fixed monthly subscriptions.

This setup tracks the exact economic counterfactual (*"what would my electricity bill have been without solar + battery?"*):

- **Actual Grid Spend:** `Grid Import × Buy Price (incl. VAT, nettarif, Energinet, elafgift) + Fixed Monthly Subscriptions`
- **Export Earnings:** `Grid Export × Sell Price (DK1/DK2 raw spot ex VAT − production tariffs incl. VAT)`
- **Counterfactual Bill (no solar):** `Total Home Consumption × Buy Price + Regular Household Subscriptions`
- **Avoided Grid Cost:** `Counterfactual Bill − Actual Grid Spend` *(automatically accounts for PV self-consumption, battery round-trip losses, peak/off-peak battery arbitrage, and any solar-only fees like rådighedsbetaling)*
- **Total Money Saved:** `Avoided Grid Cost + Export Earnings`
- **ROI / Payback:** `Total Money Saved / (Gross System Cost − Tax Deduction Cash Value)`
  - *Danish tax note:* For *håndværkerfradrag* (a *ligningsmæssigt fradrag*), enter the actual tax value (~26% of the deduction, e.g. `~13,000 DKK` for a `50,000 DKK` deduction), not the deduction amount itself. Both values are editable live in the UI.

---

## Prerequisites

1. **Home Assistant** (tested on HA Core `2026.12.x` with SQLite recorder `home-assistant_v2.db`).
2. **Live Danish prices:** [MTrab/stromligning](https://github.com/MTrab/stromligning) installed and configured with:
   - **Include sale prices for surplus production** enabled (`sensor.stromligning_production_price_vat`)
   - **Add daily prices in Nord Pool format** enabled (`sensor.stromligning_daily_prices`)
3. **Charts card:** [RomRider/apexcharts-card](https://github.com/RomRider/apexcharts-card) installed as a Lovelace resource.
4. **Eloverblik token:** A read-only refresh token from [eloverblik.dk](https://eloverblik.dk) (*Datadeling → Generer token*), saved to `~/.eloverblik_token` (`chmod 600 ~/.eloverblik_token`).
5. **Python 3.11+** on your workstation for running the backfill scripts.

---

## Quick Start

### 1. Install the Home Assistant Package
1. Copy [`homeassistant/packages/solar_economy.yaml`](homeassistant/packages/solar_economy.yaml) to `/config/packages/solar_economy.yaml` on your Home Assistant host.
2. Enable packages in `/config/configuration.yaml`:
   ```yaml
   homeassistant:
     packages: !include_dir_named packages
   ```
3. Edit `solar_economy.yaml` to match your inverter entity prefix (default `sensor.scb_*`), install date, initial fixed monthly subscription, and system cost.
4. Validate (`ha core check`) and restart Home Assistant.
5. In **Settings → Dashboards → Energy**:
   - **Grid consumption:** `sensor.grid_consumption_total` with *"Use an entity tracking the total costs"* → `sensor.solar_grid_spend_total`
   - **Return to grid:** `sensor.scb_energy_to_grid_total` with *"Use an entity tracking the total compensation"* → `sensor.solar_export_earnings_total`
   - **Battery storage:** Out = `sensor.scb_battery_discharge_total`, In = `sensor.byd_battery_charge_total`

### 2. Configure & Run the Historical Backfill
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp config.example.yaml config.yaml
# Edit config.yaml with your install date, DK1/DK2, DSO GLN, metering points, tariffs, and HA entity IDs
```

Pull your historical data (all saved into gitignored `data/`):
```bash
python3 scripts/01_fetch_eloverblik.py
python3 scripts/02_fetch_prices.py
python3 scripts/03_fetch_kostal.py        # Prompts for Kostal password (or reads KOSTAL_PASSWORD env var)
python3 scripts/04_build_dataset.py       # Prints yearly & lifetime kWh + DKK summary
```

### 3. Backfill Home Assistant's Database & Deploy Dashboard
> **IMPORTANT:** Always stop Home Assistant Core (`ha core stop`) and make a full backup of `/config/home-assistant_v2.db` and `/config/.storage/` before modifying them.

```bash
# 1. Stop HA Core, back up DB & .storage, and copy them locally into ./work/
# 2. Run the atomic SQLite statistics backfill:
python3 scripts/05_backfill_ha_db.py work/home-assistant_v2.db

# 3. Generate the Solcelleøkonomi dashboard & calibrate restore_state:
python3 scripts/06_generate_dashboard.py \
  --out-dashboard work/lovelace.solar_economy \
  --restore-state work/core.restore_state \
  --lovelace-dashboards work/lovelace_dashboards

# 4. Copy updated files back to Home Assistant, remove any stale -wal/-shm files, and run `ha core start`.
```

---

## Handling Kostal `0.0` Reboot Glitches

Some Kostal PLENTICORE firmware versions briefly report `0.0` for all lifetime energy counters for ~30–60 seconds after a reboot or HTTP 502 error, which can cause Home Assistant's `total_increasing` recorder to log massive multi-MWh spikes.

- The template sensors in `homeassistant/packages/solar_economy.yaml` include minimum-value `availability` guards (`> 10 kWh`) and single-tick sanity caps (`0 < delta < 25 kWh`) to prevent future glitches.
- If a spike ever occurs on native inverter entities, stop HA Core, back up your DB, and scrub it cleanly with:
  ```bash
  python3 scripts/repair_spikes.py work/home-assistant_v2.db --since 2026-12-21T00:00:00Z
  ```

---

## Repository Structure

```text
ha-dk-solar-economy/
├── config.example.yaml                    # Parameterized config template (DK1/DK2, DSO GLN, tariffs, entities)
├── requirements.txt
├── homeassistant/
│   └── packages/
│       └── solar_economy.yaml             # Drop-in HA package (templates, ROI, utility meters, fixed fee)
└── scripts/
    ├── common.py                          # Shared config & date helpers
    ├── 01_fetch_eloverblik.py             # Official Danish hourly grid import/export fetcher
    ├── 02_fetch_prices.py                 # Historical DK1/DK2 spot + DSO + Energinet tariffs fetcher
    ├── 03_fetch_kostal.py                 # Local Kostal PLENTICORE 5-min log & lifetime stats fetcher
    ├── 04_build_dataset.py                # Fuses energy + tariffs + fixed fees into hourly dataset
    ├── 05_backfill_ha_db.py               # Atomic SQLite Long-Term Statistics backfill
    ├── 06_generate_dashboard.py           # Generates Solcelleøkonomi Lovelace dashboard + restore calibration
    └── repair_spikes.py                   # Scrubs inverter 0.0-reset MWh spikes from HA statistics
```

## License

MIT
