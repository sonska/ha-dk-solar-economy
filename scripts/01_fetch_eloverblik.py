#!/usr/bin/env python3
"""Fetch official hourly Grid Import & Export from Danish Eloverblik API."""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta

from common import ensure_data_dir, load_config, parse_iso_date

BASE_URL = "https://api.eloverblik.dk/customerapi/api"


def api_request(method: str, path: str, token: str, payload: dict | None = None) -> dict:
    url = f"{BASE_URL}{path}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")[:400]
            if e.code in (429, 500, 502, 503, 504) and attempt < 3:
                wait = 3 * (attempt + 1)
                print(f"  HTTP {e.code} on {path}, retrying in {wait}s...", file=sys.stderr)
                time.sleep(wait)
                continue
            raise RuntimeError(f"HTTP {e.code} on {path}: {body}") from e
    raise RuntimeError(f"Failed request to {path}")


def parse_timeseries(resp: dict) -> dict[str, dict[str, float]]:
    """Return {metering_point_id: {iso_utc_hour: kwh}} (aggregating PT15M into UTC hours)."""
    out: dict[str, dict[str, float]] = {}
    for item in resp.get("result", []):
        mp_id = item.get("id")
        if not mp_id or not item.get("success"):
            print(f"  Warning: mp={mp_id} success={item.get('success')} err={item.get('errorText')}", file=sys.stderr)
            continue
        series = out.setdefault(mp_id, {})
        doc = item.get("MyEnergyData_MarketDocument", {})
        for ts in doc.get("TimeSeries", []):
            for period in ts.get("Period", []):
                start_dt = datetime.fromisoformat(period["timeInterval"]["start"].replace("Z", "+00:00"))
                step = timedelta(minutes=15) if period.get("resolution") == "PT15M" else timedelta(hours=1)
                for pt in period.get("Point", []):
                    pos = int(pt["position"]) - 1
                    qty = float(pt["out_Quantity.quantity"])
                    hr_key = (start_dt + step * pos).replace(minute=0, second=0, microsecond=0).strftime("%Y-%m-%dT%H:00:00Z")
                    series[hr_key] = round(series.get(hr_key, 0.0) + qty, 6)
    return out


def build_year_chunks(start_d: date, end_d_exclusive: date) -> list[tuple[date, date]]:
    chunks = []
    cur = start_d
    while cur < end_d_exclusive:
        nxt = min(date(cur.year + 1, 1, 1), end_d_exclusive)
        chunks.append((cur, nxt))
        cur = nxt
    return chunks


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch Eloverblik hourly grid import/export data.")
    parser.add_argument("--config", help="Path to config.yaml")
    args = parser.parse_args()

    cfg = load_config(args.config)
    data_dir = ensure_data_dir()

    refresh_token = os.environ.get("ELOVERBLIK_TOKEN", "").strip()
    if not refresh_token:
        tf = pathlib.Path(cfg["eloverblik"]["token_file"]).expanduser()
        refresh_token = tf.read_text(encoding="utf-8").strip()

    print("Exchanging Eloverblik refresh token for short-lived access token...")
    access_token = api_request("GET", "/token", refresh_token)["result"]

    print("Discovering metering points...")
    mps = api_request("GET", "/meteringpoints/meteringpoints", access_token).get("result", [])
    mp_ids: list[str] = []
    for mp in mps:
        mp_id = mp["meteringPointId"]
        mp_ids.append(mp_id)
        print(f"  MP {mp_id}: type={mp.get('typeOfMP')} supplier={mp.get('balanceSupplierName')}")
        for child in mp.get("childMeteringPoints", []) or []:
            cid = child["meteringPointId"]
            mp_ids.append(cid)
            print(f"    Child MP {cid}: type={child.get('typeOfMP')}")

    start_d = parse_iso_date(cfg["system"]["install_date"])
    end_d = date.today() + timedelta(days=1)
    combined: dict[str, dict[str, float]] = {m: {} for m in mp_ids}

    for d1, d2 in build_year_chunks(start_d, end_d):
        print(f"Fetching hourly data {d1} -> {d2} (exclusive)...")
        resp = api_request(
            "POST",
            f"/meterdata/gettimeseries/{d1.isoformat()}/{d2.isoformat()}/Hour",
            access_token,
            {"meteringPoints": {"meteringPoint": mp_ids}},
        )
        parsed = parse_timeseries(resp)
        for mp_id, series in parsed.items():
            combined.setdefault(mp_id, {}).update(series)
            print(f"  {mp_id}: +{len(series)} hours (sum={sum(series.values()):.1f} kWh)")
        time.sleep(1.0)

    out_path = data_dir / "eloverblik_hourly.json"
    out_path.write_text(json.dumps(combined, sort_keys=True), encoding="utf-8")
    print(f"\nSaved {out_path}")
    for mp_id, series in combined.items():
        if series:
            hrs = sorted(series.keys())
            print(f"  TOTAL {mp_id}: {len(hrs)} hrs ({hrs[0]} .. {hrs[-1]}), sum={sum(series.values()):.2f} kWh")


if __name__ == "__main__":
    main()
