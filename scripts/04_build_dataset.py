#!/usr/bin/env python3
"""Fuse Eloverblik hourly meter data, Kostal 5-min logs + lifetime counters,
historical Danish spot + DSO/Energinet tariffs, supplier surcharges, and fixed monthly subscriptions
into a complete hourly dataset for Home Assistant Long-Term Statistics backfill."""

from __future__ import annotations

import argparse
import calendar
import json
from collections import defaultdict
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from common import ensure_data_dir, get_tz, load_config, lookup_dated_value


def parse_valid_dt(s: str | None, tz: ZoneInfo, default_end: bool = False) -> datetime:
    if not s:
        return datetime(2099, 1, 1, tzinfo=tz) if default_end else datetime(2000, 1, 1, tzinfo=tz)
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=tz)


def build_tariff_lookup(records: list[dict], codes: set[str], tz: ZoneInfo) -> list[tuple[datetime, datetime, list[float]]]:
    items = []
    for r in records:
        if r.get("ChargeTypeCode") not in codes:
            continue
        p1 = r.get("Price1")
        if p1 is None:
            continue
        vf = parse_valid_dt(r.get("ValidFrom"), tz, False)
        vt = parse_valid_dt(r.get("ValidTo"), tz, True)
        prices = [float(r.get(f"Price{h}")) if r.get(f"Price{h}") is not None else float(p1) for h in range(1, 25)]
        items.append((vf, vt, prices))
    items.sort(key=lambda x: x[0])
    return items


def lookup_tariff(table: list[tuple[datetime, datetime, list[float]]], dt_local: datetime) -> float:
    val = 0.0
    h = dt_local.hour
    for vf, vt, prices in table:
        if vf <= dt_local < vt:
            val = prices[h]
    return val


def parse_kostal_logs(log_dir) -> dict[str, dict[str, float]]:
    rows_by_ts: dict[int, tuple[float, float, float, float, float, float]] = {}
    if not log_dir.exists():
        return {}

    for tsv in sorted(log_dir.glob("*.tsv")):
        lines = tsv.read_text(encoding="utf-8").splitlines()
        if len(lines) < 8:
            continue
        cols = lines[6].split("\t")
        try:
            idx = [cols.index(c) for c in ("Zeit", "DC1 P", "DC2 P", "DC3 P", "HC1 P", "HC2 P", "HC3 P")]
        except ValueError:
            continue
        max_i = max(idx)
        for line in lines[7:]:
            parts = line.split("\t")
            if len(parts) <= max_i or not parts[idx[0]].isdigit():
                continue
            try:
                ts = int(parts[idx[0]])
                vals = [float(parts[i]) if parts[i] not in ("", "-") else 0.0 for i in idx[1:]]
            except ValueError:
                continue
            rows_by_ts[ts] = tuple(vals)  # type: ignore[assignment]

    sorted_ts = sorted(rows_by_ts)
    if not sorted_ts:
        return {}

    hourly: dict[str, dict[str, float]] = {}
    prev_ts = sorted_ts[0]
    for ts in sorted_ts[1:]:
        dt = ts - prev_ts
        prev_ts = ts
        if dt <= 0 or dt > 900:
            dt = 300
        dt_h = dt / 3600.0
        dc1, dc2, dc3, hc1, hc2, hc3 = rows_by_ts[ts]
        hr_key = datetime.fromtimestamp(ts, timezone.utc).replace(minute=0, second=0, microsecond=0).strftime("%Y-%m-%dT%H:00:00Z")
        b = hourly.setdefault(hr_key, {"pv1": 0.0, "pv2": 0.0, "bat_chg": 0.0, "bat_dis": 0.0, "home_bat": 0.0, "home_pv": 0.0})
        b["pv1"] += max(dc1, 0.0) * dt_h / 1000.0
        b["pv2"] += max(dc2, 0.0) * dt_h / 1000.0
        b["bat_chg"] += max(-dc3, 0.0) * dt_h / 1000.0
        b["bat_dis"] += max(dc3, 0.0) * dt_h / 1000.0
        b["home_bat"] += max(hc1, 0.0) * dt_h / 1000.0
        b["home_pv"] += max(hc2, 0.0) * dt_h / 1000.0
    return hourly


def main() -> None:
    parser = argparse.ArgumentParser(description="Build fused hourly energy + financial dataset.")
    parser.add_argument("--config", help="Path to config.yaml")
    args = parser.parse_args()

    cfg = load_config(args.config)
    tz = get_tz(cfg)
    data_dir = ensure_data_dir()
    vat_mult = 1.0 + float(cfg["system"].get("vat_rate", 0.25))

    spot = json.loads((data_dir / "spot_hourly.json").read_text(encoding="utf-8"))
    tariffs = json.loads((data_dir / "tariffs_raw.json").read_text(encoding="utf-8"))
    eloverblik = json.loads((data_dir / "eloverblik_hourly.json").read_text(encoding="utf-8"))

    t_cfg = cfg["tariffs"]
    dso_cons = build_tariff_lookup(tariffs["dso"], set(t_cfg["dso_consumption_codes"]), tz)
    dso_feed = build_tariff_lookup(tariffs["dso"], set(t_cfg["dso_feed_in_codes"]), tz)
    eg_trans = build_tariff_lookup(tariffs["energinet"], {"40000"}, tz)
    eg_sys = build_tariff_lookup(tariffs["energinet"], {"41000"}, tz)
    eg_pso = build_tariff_lookup(tariffs["energinet"], {"42000"}, tz)
    eg_elafgift = build_tariff_lookup(tariffs["energinet"], {"EA-002" if t_cfg.get("reduced_elafgift") else "EA-001"}, tz)
    eg_indf = build_tariff_lookup(tariffs["energinet"], {"40010"}, tz)
    eg_indf_extra = build_tariff_lookup(tariffs["energinet"], {"40010-2"}, tz)
    eg_bal_prod = build_tariff_lookup(tariffs["energinet"], {"45012"}, tz)

    # 1. Build hourly buy & sell price table
    hourly_prices: dict[str, dict[str, float]] = {}
    for hr_utc, sp in sorted(spot.items()):
        dt_local = datetime.fromisoformat(hr_utc.replace("Z", "+00:00")).astimezone(tz)
        d = dt_local.date()
        surcharge_ex = lookup_dated_value(t_cfg.get("buy_surcharges_ex_vat", []), d, "dkk_per_kwh", 0.0)
        sell_fee_ex = lookup_dated_value(t_cfg.get("sell_fees_ex_vat", []), d, "dkk_per_kwh", 0.0)

        buy_ex = (
            sp + surcharge_ex
            + lookup_tariff(dso_cons, dt_local)
            + lookup_tariff(eg_trans, dt_local)
            + lookup_tariff(eg_sys, dt_local)
            + lookup_tariff(eg_pso, dt_local)
            + lookup_tariff(eg_elafgift, dt_local)
        )
        prod_tariffs_ex = (
            lookup_tariff(dso_feed, dt_local)
            + lookup_tariff(eg_indf, dt_local)
            + lookup_tariff(eg_indf_extra, dt_local)
            + lookup_tariff(eg_bal_prod, dt_local)
            + sell_fee_ex
        )
        # Private Danish solar export: raw spot has no VAT; production/handling tariffs carry VAT
        hourly_prices[hr_utc] = {
            "buy": round(buy_ex * vat_mult, 5),
            "sell": round(sp - prod_tariffs_ex * vat_mult, 5),
            "spot": round(sp, 5),
        }
    (data_dir / "hourly_prices.json").write_text(json.dumps(hourly_prices, sort_keys=True), encoding="utf-8")

    # 2. Load Eloverblik series
    cons_mp = cfg["eloverblik"]["consumption_mp_id"]
    prod_mp = cfg["eloverblik"]["production_mp_id"]
    fb_mp = cfg["eloverblik"].get("production_fallback_mp_id") or ""
    imp_s = eloverblik[cons_mp]
    exp_s = dict(eloverblik.get(fb_mp, {})) if fb_mp else {}
    exp_s.update(eloverblik.get(prod_mp, {}))
    all_hours = sorted(imp_s.keys())

    # 3. Load Kostal logs & lifetime counters (if available)
    kostal_hr = parse_kostal_logs(data_dir / "kostal_logs")
    kstats_path = data_dir / "kostal_statistics_snapshot.json"
    kstats = json.loads(kstats_path.read_text(encoding="utf-8")) if kstats_path.exists() else {}

    measured_set = set(kostal_hr.keys())
    pre_hours = [hr for hr in all_hours if hr not in measured_set]

    # Build seasonal (month, local_hour) profile from measured Kostal hours for pre-buffer calibration
    raw_pre: dict[str, list[float]] = {hr: [0.0, 0.0, 0.0, 0.0, 0.0] for hr in pre_hours}
    scale = [0.0, 0.0, 0.0, 0.0, 0.0]

    if kostal_hr and kstats:
        prof_sum = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0, 0.0, 0])
        m_exp_sum = defaultdict(float)
        m_exp_days = defaultdict(set)
        for hr, v in kostal_hr.items():
            dt_l = datetime.fromisoformat(hr.replace("Z", "+00:00")).astimezone(tz)
            p = prof_sum[(dt_l.month, dt_l.hour)]
            p[0] += v["pv1"]
            p[1] += v["pv2"]
            p[2] += v["home_pv"] + v["home_bat"]
            p[3] += v["bat_chg"]
            p[4] += v["bat_dis"]
            p[5] += 1
            m_exp_sum[dt_l.month] += exp_s.get(hr, 0.0)
            m_exp_days[dt_l.month].add(dt_l.date())

        prof_avg = {mk: [p[i] / p[5] for i in range(5)] for mk, p in prof_sum.items() if p[5] > 0}
        avg_daily_exp = {m: m_exp_sum[m] / max(len(m_exp_days[m]), 1) for m in range(1, 13)}

        daily_exp = defaultdict(float)
        for hr in all_hours:
            dt_l = datetime.fromisoformat(hr.replace("Z", "+00:00")).astimezone(tz)
            daily_exp[dt_l.date()] += exp_s.get(hr, 0.0)

        for hr in pre_hours:
            dt_l = datetime.fromisoformat(hr.replace("Z", "+00:00")).astimezone(tz)
            base = prof_avg.get((dt_l.month, dt_l.hour), [0.0] * 5)
            m_avg = avg_daily_exp.get(dt_l.month, 0.0)
            mod = max(0.35, min(1.80, 0.50 + 0.50 * (daily_exp[dt_l.date()] / m_avg))) if m_avg > 1.0 else 1.0
            raw_pre[hr] = [x * mod for x in base]

        meas_in = [hr for hr in all_hours if hr in measured_set]
        extra_after = [hr for hr in kostal_hr if hr > all_hours[-1]]
        meas_tot = [
            sum(kostal_hr[hr]["pv1"] for hr in meas_in),
            sum(kostal_hr[hr]["pv2"] for hr in meas_in),
            sum(kostal_hr[hr]["home_pv"] + kostal_hr[hr]["home_bat"] for hr in meas_in),
            sum(kostal_hr[hr]["bat_chg"] for hr in meas_in),
            sum(kostal_hr[hr]["bat_dis"] for hr in meas_in),
        ]
        after_tot = [
            sum(kostal_hr[hr]["pv1"] for hr in extra_after),
            sum(kostal_hr[hr]["pv2"] for hr in extra_after),
            sum(kostal_hr[hr]["home_pv"] + kostal_hr[hr]["home_bat"] for hr in extra_after),
            sum(kostal_hr[hr]["bat_chg"] for hr in extra_after),
            sum(kostal_hr[hr]["bat_dis"] for hr in extra_after),
        ]
        lt_targets = [
            kstats.get("Statistic:EnergyPv1:Total", 0.0) / 1000.0 - after_tot[0],
            kstats.get("Statistic:EnergyPv2:Total", 0.0) / 1000.0 - after_tot[1],
            kstats.get("Statistic:EnergyHomeOwn:Total", 0.0) / 1000.0 - after_tot[2],
            (kstats.get("Statistic:EnergyChargePv:Total", 0.0) + kstats.get("Statistic:EnergyChargeGrid:Total", 0.0)) / 1000.0 - after_tot[3],
            kstats.get("Statistic:EnergyDischarge:Total", 0.0) / 1000.0 - after_tot[4],
        ]
        rem_targets = [max(0.0, lt_targets[i] - meas_tot[i]) for i in range(5)]
        raw_sums = [sum(v[i] for v in raw_pre.values()) for i in range(5)]
        scale = [rem_targets[i] / raw_sums[i] if raw_sums[i] > 0 else 0.0 for i in range(5)]

    # 4. Assemble final hourly dataset
    fixed_cfg = t_cfg.get("fixed_monthly_fees_incl_vat", [])
    seen_days = set()
    out_rows = []
    by_year = defaultdict(lambda: defaultdict(float))
    totals = defaultdict(float)

    for hr in all_hours:
        grid_imp = imp_s.get(hr, 0.0)
        grid_exp = exp_s.get(hr, 0.0)
        if hr in measured_set:
            k = kostal_hr[hr]
            pv1, pv2 = k["pv1"], k["pv2"]
            home_own = k["home_pv"] + k["home_bat"]
            bat_chg, bat_dis = k["bat_chg"], k["bat_dis"]
            measured = 1
        else:
            rp = raw_pre[hr]
            pv1, pv2, home_own, bat_chg, bat_dis = [rp[i] * scale[i] for i in range(5)]
            measured = 0

        home_tot = grid_imp + home_own
        pr = hourly_prices.get(hr, {"buy": 0.0, "sell": 0.0})
        buy_p, sell_p = pr["buy"], pr["sell"]

        dt_l = datetime.fromisoformat(hr.replace("Z", "+00:00")).astimezone(tz)
        dk_day = dt_l.date()
        if dk_day not in seen_days:
            seen_days.add(dk_day)
            days_in_m = calendar.monthrange(dt_l.year, dt_l.month)[1]
            tot_m_fee = lookup_dated_value(fixed_cfg, dk_day, "total_dkk", 0.0)
            solar_extra_fee = lookup_dated_value(fixed_cfg, dk_day, "solar_only_extra_dkk", 0.0)
            fixed_day = tot_m_fee / days_in_m
            fixed_cf_day = (tot_m_fee - solar_extra_fee) / days_in_m
        else:
            fixed_day = 0.0
            fixed_cf_day = 0.0

        spend = grid_imp * buy_p + fixed_day
        earn = grid_exp * sell_p
        cf = home_tot * buy_p + fixed_cf_day
        avoid = cf - spend
        saved = avoid + earn
        net = spend - earn

        out_rows.append({
            "hr": hr, "m": measured,
            "imp": round(grid_imp, 5), "exp": round(grid_exp, 5),
            "pv1": round(pv1, 5), "pv2": round(pv2, 5),
            "bchg": round(bat_chg, 5), "bdis": round(bat_dis, 5),
            "home": round(home_tot, 5),
            "spend": round(spend, 5), "earn": round(earn, 5),
            "cf": round(cf, 5), "avoid": round(avoid, 5),
            "saved": round(saved, 5), "net": round(net, 5),
        })

        for d in (by_year[str(dt_l.year)], totals):
            d["pv"] += pv1 + pv2
            d["imp"] += grid_imp
            d["exp"] += grid_exp
            d["spend"] += spend
            d["earn"] += earn
            d["avoid"] += avoid
            d["saved"] += saved

    out_path = data_dir / "lifetime_hourly.json"
    out_path.write_text(json.dumps(out_rows), encoding="utf-8")
    print(f"Saved {len(out_rows)} hourly records -> {out_path}\n")
    print(f"{'Year':6s} | {'Solar kWh':>9s} | {'Import':>8s} | {'Export':>7s} | {'Spend':>10s} | {'Earn':>9s} | {'Avoid':>10s} | {'SAVED':>10s}")
    for yr in sorted(by_year):
        d = by_year[yr]
        print(f"{yr:6s} | {d['pv']:9.1f} | {d['imp']:8.1f} | {d['exp']:7.1f} | {d['spend']:10.2f} | {d['earn']:9.2f} | {d['avoid']:10.2f} | {d['saved']:10.2f}")
    print("-" * 88)
    print(f"{'TOTAL':6s} | {totals['pv']:9.1f} | {totals['imp']:8.1f} | {totals['exp']:7.1f} | {totals['spend']:10.2f} | {totals['earn']:9.2f} | {totals['avoid']:10.2f} | {totals['saved']:10.2f}")


if __name__ == "__main__":
    main()
