#!/usr/bin/env python3
"""Fetch historical Danish spot prices (Elspotprices + Oct 2025+ DayAheadPrices)
and DSO / Energinet DatahubPricelist tariffs from api.energidataservice.dk."""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta

from common import ensure_data_dir, load_config, parse_iso_date

EDS_BASE = "https://api.energidataservice.dk/dataset"
DAYAHEAD_SWITCH_DATE = date(2025, 10, 1)


def eds_get(dataset: str, params: dict[str, str]) -> list[dict]:
    qs = urllib.parse.urlencode(params)
    url = f"{EDS_BASE}/{dataset}?{qs}"
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "ha-dk-solar-economy/1.0"})
    for attempt in range(6):
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                return json.loads(resp.read().decode("utf-8")).get("records", [])
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")[:300]
            if e.code in (429, 500, 502, 503, 504) and attempt < 5:
                m = re.search(r"Try again in (\d+) seconds", body)
                wait = int(m.group(1)) + 3 if m else 15 * (attempt + 1)
                print(f"  EDS HTTP {e.code} on {dataset}, sleeping {wait}s...", file=sys.stderr, flush=True)
                time.sleep(wait)
                continue
            raise RuntimeError(f"EDS HTTP {e.code} on {dataset}: {body}") from e
    raise RuntimeError(f"EDS failed on {dataset}")


def fetch_spot_prices(data_dir, price_area: str, start_d: date) -> dict[str, float]:
    """Return {iso_utc_hour: spot_dkk_per_kwh_ex_vat}."""
    elspot_cache = data_dir / f"cache_elspot_{price_area}.json"
    da_cache = data_dir / f"cache_dayahead_{price_area}.json"
    spot: dict[str, float] = {}

    if start_d < DAYAHEAD_SWITCH_DATE:
        if elspot_cache.exists():
            elspot = json.loads(elspot_cache.read_text(encoding="utf-8"))
            print(f"Loaded {len(elspot)} cached Elspotprices ({price_area})")
        else:
            s_str = (start_d - timedelta(days=1)).isoformat() + "T00:00"
            e_str = DAYAHEAD_SWITCH_DATE.isoformat() + "T00:00"
            print(f"Fetching Elspotprices ({price_area}) {s_str} -> {e_str}...", flush=True)
            recs = eds_get("Elspotprices", {
                "start": s_str,
                "end": e_str,
                "filter": json.dumps({"PriceArea": [price_area]}),
                "columns": "HourUTC,SpotPriceDKK",
                "limit": "0",
            })
            elspot = {}
            for r in recs:
                val = r.get("SpotPriceDKK")
                if val is None:
                    continue
                hr = r["HourUTC"]
                if not hr.endswith("Z"):
                    hr += "Z"
                elspot[hr] = round(float(val) / 1000.0, 6)
            elspot_cache.write_text(json.dumps(elspot, sort_keys=True), encoding="utf-8")
            print(f"  got {len(elspot)} hourly Elspotprices", flush=True)
            time.sleep(2.0)
        spot.update(elspot)

    if da_cache.exists():
        da = json.loads(da_cache.read_text(encoding="utf-8"))
        print(f"Loaded {len(da)} cached DayAheadPrices ({price_area})")
    else:
        s_da = max(start_d - timedelta(days=1), DAYAHEAD_SWITCH_DATE).isoformat() + "T00:00"
        e_da = (date.today() + timedelta(days=2)).isoformat() + "T00:00"
        print(f"Fetching DayAheadPrices ({price_area}) {s_da} -> {e_da}...", flush=True)
        recs = eds_get("DayAheadPrices", {
            "start": s_da,
            "end": e_da,
            "filter": json.dumps({"PriceArea": [price_area]}),
            "columns": "TimeUTC,DayAheadPriceDKK",
            "limit": "0",
        })
        buckets: dict[str, list[float]] = {}
        for r in recs:
            val = r.get("DayAheadPriceDKK")
            if val is None:
                continue
            dt = datetime.fromisoformat(r["TimeUTC"].replace("Z", "+00:00"))
            hr = dt.replace(minute=0, second=0, microsecond=0).strftime("%Y-%m-%dT%H:00:00Z")
            buckets.setdefault(hr, []).append(float(val) / 1000.0)
        da = {hr: round(sum(v) / len(v), 6) for hr, v in buckets.items()}
        da_cache.write_text(json.dumps(da, sort_keys=True), encoding="utf-8")
        print(f"  got {len(da)} hourly DayAheadPrices", flush=True)
        time.sleep(2.0)
    spot.update(da)
    return spot


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch historical Danish spot prices and DSO/Energinet tariffs.")
    parser.add_argument("--config", help="Path to config.yaml")
    args = parser.parse_args()

    cfg = load_config(args.config)
    data_dir = ensure_data_dir()
    price_area = cfg["system"]["price_area"]
    start_d = parse_iso_date(cfg["system"]["install_date"])
    dso_gln = cfg["tariffs"]["dso_gln"]
    eg_gln = cfg["tariffs"]["energinet_gln"]

    spot = fetch_spot_prices(data_dir, price_area, start_d)
    (data_dir / "spot_hourly.json").write_text(json.dumps(spot, sort_keys=True), encoding="utf-8")
    hrs = sorted(spot.keys())
    print(f"Saved {len(hrs)} hourly spot prices ({hrs[0]} .. {hrs[-1]})")

    tariffs_path = data_dir / "tariffs_raw.json"
    print(f"Fetching DSO tariffs (GLN {dso_gln})...", flush=True)
    dso_recs = eds_get("DatahubPricelist", {
        "filter": json.dumps({"GLN_Number": [dso_gln], "ChargeType": ["D03"]}),
        "limit": "0",
    })
    print(f"  got {len(dso_recs)} DSO D03 records", flush=True)
    time.sleep(2.0)

    print(f"Fetching Energinet tariffs (GLN {eg_gln})...", flush=True)
    eg_recs = eds_get("DatahubPricelist", {
        "filter": json.dumps({"GLN_Number": [eg_gln], "ChargeType": ["D03"]}),
        "limit": "0",
    })
    print(f"  got {len(eg_recs)} Energinet D03 records", flush=True)

    tariffs_path.write_text(
        json.dumps({"dso": dso_recs, "energinet": eg_recs}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"Saved {tariffs_path}")


if __name__ == "__main__":
    main()
