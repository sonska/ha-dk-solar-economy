#!/usr/bin/env python3
"""Atomically backfill hourly energy & financial Long-Term Statistics into a stopped
Home Assistant SQLite recorder database (`home-assistant_v2.db`)."""

from __future__ import annotations

import argparse
import json
import pathlib
import sqlite3
from collections import defaultdict
from datetime import datetime, timezone

from common import ensure_data_dir, get_tz, load_config


def ensure_meta(cur: sqlite3.Cursor, stat_id: str, unit: str, unit_class: str | None) -> int:
    row = cur.execute("SELECT id FROM statistics_meta WHERE statistic_id = ?", (stat_id,)).fetchone()
    if row:
        return int(row[0])
    cur.execute(
        """
        INSERT INTO statistics_meta (statistic_id, source, unit_of_measurement, unit_class, has_mean, has_sum, name, mean_type)
        VALUES (?, 'recorder', ?, ?, 0, 1, NULL, 0)
        """,
        (stat_id, unit, unit_class),
    )
    return int(cur.lastrowid)


def main() -> None:
    parser = argparse.ArgumentParser(description="Backfill lifetime hourly statistics into home-assistant_v2.db.")
    parser.add_argument("db_path", help="Path to stopped copy of home-assistant_v2.db")
    parser.add_argument("--config", help="Path to config.yaml")
    args = parser.parse_args()

    cfg = load_config(args.config)
    tz = get_tz(cfg)
    data_dir = ensure_data_dir()
    currency = cfg["system"].get("currency", "DKK")
    ent = cfg["home_assistant"]["entities"]

    series_spec = [
        (ent["grid_import"], "imp", "kWh", "energy"),
        (ent["grid_export"], "exp", "kWh", "energy"),
        (ent["pv1"], "pv1", "kWh", "energy"),
        (ent["pv2"], "pv2", "kWh", "energy"),
        (ent["solar_total"], "pv_tot", "kWh", "energy"),
        (ent["battery_charge"], "bchg", "kWh", "energy"),
        (ent["battery_discharge"], "bdis", "kWh", "energy"),
        (ent["home_consumption"], "home", "kWh", "energy"),
        (ent["energy_grid_cost"], "spend", currency, None),
        (ent["energy_grid_compensation"], "earn", currency, None),
        (ent["solar_grid_spend"], "spend", currency, None),
        (ent["solar_export_earnings"], "earn", currency, None),
        (ent["solar_counterfactual_bill"], "cf", currency, None),
        (ent["solar_avoided_cost"], "avoid", currency, None),
        (ent["solar_total_savings"], "saved", currency, None),
        (ent["solar_net_bill"], "net", currency, None),
    ]

    rows = json.loads((data_dir / "lifetime_hourly.json").read_text(encoding="utf-8"))
    parsed = []
    for r in rows:
        ts = datetime.fromisoformat(r["hr"].replace("Z", "+00:00")).timestamp()
        r2 = dict(r)
        r2["pv_tot"] = r["pv1"] + r["pv2"]
        r2["ts"] = ts
        parsed.append(r2)

    cutoff_ts = parsed[-1]["ts"]
    last_dt_local = datetime.fromtimestamp(cutoff_ts, timezone.utc).astimezone(tz)
    cur_yr = last_dt_local.year
    cur_q = (last_dt_local.month - 1) // 3 + 1
    cur_m = last_dt_local.month

    cal = {
        "lifetime": defaultdict(float),
        "current_year": defaultdict(float),
        "current_quarter": defaultdict(float),
        "current_month": defaultdict(float),
        "by_year": defaultdict(lambda: defaultdict(float)),
        "by_quarter": defaultdict(lambda: defaultdict(float)),
    }
    for r in parsed:
        dt_l = datetime.fromtimestamp(r["ts"], timezone.utc).astimezone(tz)
        yr = str(dt_l.year)
        qtr = f"{dt_l.year}-Q{(dt_l.month - 1) // 3 + 1}"
        for k in ("imp", "exp", "pv_tot", "home", "spend", "earn", "cf", "avoid", "saved", "net"):
            v = float(r[k])
            cal["lifetime"][k] += v
            cal["by_year"][yr][k] += v
            cal["by_quarter"][qtr][k] += v
            if dt_l.year == cur_yr:
                cal["current_year"][k] += v
                if (dt_l.month - 1) // 3 + 1 == cur_q:
                    cal["current_quarter"][k] += v
                if dt_l.month == cur_m:
                    cal["current_month"][k] += v

    cal_out = {
        "as_of_utc": rows[-1]["hr"],
        "lifetime": {k: round(v, 4) for k, v in cal["lifetime"].items()},
        "current_year": {k: round(v, 4) for k, v in cal["current_year"].items()},
        "current_quarter": {k: round(v, 4) for k, v in cal["current_quarter"].items()},
        "current_month": {k: round(v, 4) for k, v in cal["current_month"].items()},
        "by_year": {yr: {k: round(v, 2) for k, v in d.items()} for yr, d in sorted(cal["by_year"].items())},
        "by_quarter": {q: {k: round(v, 2) for k, v in d.items()} for q, d in sorted(cal["by_quarter"].items())},
    }
    (data_dir / "calibration_summary.json").write_text(json.dumps(cal_out, indent=2), encoding="utf-8")

    db_path = pathlib.Path(args.db_path)
    conn = sqlite3.connect(str(db_path))
    try:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")

        for stat_id, field, unit, unit_class in series_spec:
            meta_id = ensure_meta(cur, stat_id, unit, unit_class)
            cum = 0.0
            inserts = []
            for r in parsed:
                cum += float(r[field])
                ts = r["ts"]
                val = round(cum, 5)
                inserts.append((ts + 3600.0, meta_id, ts, val, val))
            final_sum = inserts[-1][4]

            cur.execute("DELETE FROM statistics WHERE metadata_id = ? AND start_ts <= ?", (meta_id, cutoff_ts))
            first_live = cur.execute(
                "SELECT start_ts, sum FROM statistics WHERE metadata_id = ? AND start_ts > ? ORDER BY start_ts ASC LIMIT 1",
                (meta_id, cutoff_ts),
            ).fetchone()
            if first_live is not None and first_live[1] is not None:
                shift = final_sum - float(first_live[1])
                cur.execute("UPDATE statistics SET sum = sum + ? WHERE metadata_id = ? AND start_ts > ?", (shift, meta_id, cutoff_ts))

            cur.execute("DELETE FROM statistics_short_term WHERE metadata_id = ? AND start_ts <= ?", (meta_id, cutoff_ts))
            first_st = cur.execute(
                "SELECT start_ts, sum FROM statistics_short_term WHERE metadata_id = ? AND start_ts > ? ORDER BY start_ts ASC LIMIT 1",
                (meta_id, cutoff_ts),
            ).fetchone()
            if first_st is not None and first_st[1] is not None:
                shift_st = final_sum - float(first_st[1])
                cur.execute("UPDATE statistics_short_term SET sum = sum + ? WHERE metadata_id = ? AND start_ts > ?", (shift_st, meta_id, cutoff_ts))

            # For monetary accumulators that will also be calibrated in core.restore_state,
            # sync state = sum on existing short_term/hourly rows > cutoff_ts to prevent a double-count jump on boot.
            if unit_class is None:
                cur.execute("UPDATE statistics SET state = sum WHERE metadata_id = ? AND start_ts > ?", (meta_id, cutoff_ts))
                cur.execute("UPDATE statistics_short_term SET state = sum WHERE metadata_id = ? AND start_ts > ?", (meta_id, cutoff_ts))

            cur.executemany(
                """
                INSERT INTO statistics (created, created_ts, metadata_id, start, start_ts, mean, mean_weight, min, max, last_reset, last_reset_ts, state, sum)
                VALUES (NULL, ?, ?, NULL, ?, NULL, NULL, NULL, NULL, NULL, NULL, ?, ?)
                """,
                inserts,
            )
            print(f"  Backfilled {stat_id:50s}: {len(inserts)} hrs -> {final_sum:12.2f} {unit}")

        conn.commit()
        res = cur.execute("PRAGMA integrity_check").fetchall()
        print(f"\nPRAGMA integrity_check: {res}")
        if res != [("ok",)]:
            raise RuntimeError(f"SQLite integrity check failed: {res}")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    main()
