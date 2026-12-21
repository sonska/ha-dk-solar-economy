#!/usr/bin/env python3
"""Pull all stored 5-minute historical logdata + lifetime EnergyFlow counters
from a local Kostal PLENTICORE inverter via pykoplenti."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import io
import json
import os
import sys
from datetime import datetime, timedelta, timezone

import aiohttp
from pykoplenti import ApiClient

from common import ensure_data_dir, load_config, parse_iso_date


async def run(cfg: dict, password: str) -> None:
    data_dir = ensure_data_dir()
    log_dir = data_dir / "kostal_logs"
    log_dir.mkdir(parents=True, exist_ok=True)

    host = cfg["kostal"]["host"]
    install_d = parse_iso_date(cfg["system"]["install_date"])
    min_dt = datetime(install_d.year, install_d.month, install_d.day)

    async with aiohttp.ClientSession() as session:
        client = ApiClient(session, host)
        await client.login(password)
        print(f"Logged in to Kostal inverter at {host}")

        stats_raw = await client.get_process_data_values("scb:statistic:EnergyFlow")
        stats = {}
        for _, coll in stats_raw.items():
            for pid, pd in coll.items():
                stats[pid] = pd.value
        (data_dir / "kostal_statistics_snapshot.json").write_text(
            json.dumps(stats, indent=2, sort_keys=True), encoding="utf-8"
        )
        print(f"Saved {len(stats)} EnergyFlow counters -> kostal_statistics_snapshot.json")

        # Download 85-day chunks walking backward until inverter memory is exhausted
        end_dt = datetime.now()
        empty_streak = 0
        chunks_meta = []

        while end_dt > min_dt and empty_streak < 2:
            begin_dt = max(min_dt, end_dt - timedelta(days=85))
            buf = io.StringIO()
            print(f"Downloading logdata {begin_dt.strftime('%Y-%m-%d')} -> {end_dt.strftime('%Y-%m-%d')}...", flush=True)
            try:
                await client.download_logdata(buf, begin=begin_dt, end=end_dt)
            except Exception as e:
                print(f"  Error: {e}", file=sys.stderr)
                empty_streak += 1
                end_dt = begin_dt - timedelta(days=1)
                continue

            content = buf.getvalue()
            lines = [l for l in content.splitlines() if l.strip()]
            data_lines = [l for l in lines if l and l[0].isdigit()]
            print(f"  rows={len(data_lines)}", flush=True)
            if not data_lines:
                empty_streak += 1
            else:
                empty_streak = 0
                fname = log_dir / f"log_{begin_dt.strftime('%Y%m%d')}_{end_dt.strftime('%Y%m%d')}.tsv"
                fname.write_text(content, encoding="utf-8")
                first_ts = int(data_lines[0].split("\t")[0])
                last_ts = int(data_lines[-1].split("\t")[0])
                chunks_meta.append({
                    "file": fname.name,
                    "rows": len(data_lines),
                    "first_utc": datetime.fromtimestamp(first_ts, timezone.utc).isoformat(),
                    "last_utc": datetime.fromtimestamp(last_ts, timezone.utc).isoformat(),
                })
            end_dt = begin_dt - timedelta(days=1)

        await client.logout()
        (data_dir / "kostal_logs_index.json").write_text(json.dumps(chunks_meta, indent=2), encoding="utf-8")
        print(f"\nDownloaded {len(chunks_meta)} chunks into {log_dir}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Pull Kostal PLENTICORE local logdata and lifetime stats.")
    parser.add_argument("--config", help="Path to config.yaml")
    args = parser.parse_args()
    cfg = load_config(args.config)
    if not cfg.get("kostal", {}).get("enabled", True):
        print("Kostal integration disabled in config.yaml; skipping.")
        return

    password = os.environ.get("KOSTAL_PASSWORD", "").strip()
    if not password:
        if not sys.stdin.isatty():
            password = sys.stdin.read().strip()
        else:
            password = getpass.getpass("Kostal Plant Owner password: ").strip()
    if not password:
        print("Error: No Kostal password provided (set KOSTAL_PASSWORD or enter interactively).", file=sys.stderr)
        sys.exit(1)

    asyncio.run(run(cfg, password))


if __name__ == "__main__":
    main()
