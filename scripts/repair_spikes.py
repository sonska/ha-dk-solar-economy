#!/usr/bin/env python3
"""Utility to scrub sudden 0.0-reset / inverter-reboot spikes from Home Assistant
`statistics` and `statistics_short_term` tables on a stopped `home-assistant_v2.db`."""

from __future__ import annotations

import argparse
import pathlib
import sqlite3
from datetime import datetime, timezone

from common import load_config


def clean_table(cur: sqlite3.Cursor, table: str, meta_id: int, start_ts_min: float, max_step: float) -> float:
    rows = cur.execute(
        f"SELECT id, start_ts, state, sum FROM {table} WHERE metadata_id = ? AND start_ts >= ? ORDER BY start_ts ASC",
        (meta_id, start_ts_min),
    ).fetchall()
    if len(rows) < 2:
        return 0.0

    _, _, prev_state, prev_sum = rows[0]
    prev_sum = float(prev_sum)
    prev_state = float(prev_state) if prev_state is not None else prev_sum
    fixed = []
    cum_removed = 0.0

    for row_id, _, st, sm in rows[1:]:
        raw_sm = float(sm)
        raw_st = float(st) if st is not None else raw_sm
        raw_delta = raw_sm - prev_sum
        prev_sum = raw_sm

        if abs(raw_delta) > max_step:
            st_diff = raw_st - prev_state
            true_delta = st_diff if (0.0 <= st_diff <= max_step) else 0.0
            cum_removed += (raw_delta - true_delta)

        fixed.append((round(raw_sm - cum_removed, 5), row_id))
        if raw_st > 0:
            prev_state = raw_st

    if abs(cum_removed) > 1e-6:
        cur.executemany(f"UPDATE {table} SET sum = ? WHERE id = ?", fixed)
    return cum_removed


def main() -> None:
    parser = argparse.ArgumentParser(description="Remove inverter 0.0-glitch spikes from HA statistics.")
    parser.add_argument("db_path", help="Path to stopped home-assistant_v2.db")
    parser.add_argument("--since", required=True, help="ISO UTC timestamp to start scanning from, e.g. 2026-12-21T00:00:00Z")
    parser.add_argument("--max-kwh-step", type=float, default=25.0, help="Max legitimate hourly/5m kWh delta (default: 25)")
    parser.add_argument("--max-money-step", type=float, default=100.0, help="Max legitimate hourly/5m currency delta (default: 100)")
    parser.add_argument("--config", help="Path to config.yaml")
    args = parser.parse_args()

    cfg = load_config(args.config)
    ent = cfg["home_assistant"]["entities"]
    anchor_ts = datetime.fromisoformat(args.since.replace("Z", "+00:00")).astimezone(timezone.utc).timestamp()

    energy_ids = [ent[k] for k in ("grid_import", "grid_export", "pv1", "pv2", "solar_total", "battery_charge", "battery_discharge", "home_consumption")]
    money_ids = [ent[k] for k in ("energy_grid_cost", "energy_grid_compensation", "solar_grid_spend", "solar_export_earnings", "solar_counterfactual_bill", "solar_avoided_cost", "solar_total_savings", "solar_net_bill")]

    conn = sqlite3.connect(str(pathlib.Path(args.db_path)))
    cur = conn.cursor()
    cur.execute("BEGIN IMMEDIATE")
    try:
        for group, limit in ((energy_ids, args.max_kwh_step), (money_ids, args.max_money_step)):
            for sid in group:
                row = cur.execute("SELECT id FROM statistics_meta WHERE statistic_id = ?", (sid,)).fetchone()
                if not row:
                    continue
                mid = int(row[0])
                r_hr = clean_table(cur, "statistics", mid, anchor_ts, limit)
                r_st = clean_table(cur, "statistics_short_term", mid, anchor_ts, limit)
                if abs(r_hr) > 1e-6 or abs(r_st) > 1e-6:
                    print(f"Cleaned {sid:48s}: hourly={r_hr:+.2f}, short_term={r_st:+.2f}")
        conn.commit()
        res = cur.execute("PRAGMA integrity_check").fetchall()
        print("PRAGMA integrity_check:", res)
        if res != [("ok",)]:
            raise RuntimeError(f"Integrity failed: {res}")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    main()
