#!/usr/bin/env python3
"""Generate the Solcelleøkonomi Lovelace dashboard JSON and optionally calibrate
Home Assistant's `.storage/core.restore_state` and register the dashboard in `.storage/lovelace_dashboards`."""

from __future__ import annotations

import argparse
import json
import pathlib
from datetime import datetime, timezone

from common import ensure_data_dir, load_config


def build_yearly_markdown(cal: dict, currency: str) -> str:
    lines = [
        f"| År | Sol (kWh) | Køb (kWh) | Salg (kWh) | Eludgift ({currency}) | Salgsindtægt ({currency}) | Undgået ({currency}) | **Sparet i alt ({currency})** |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for yr, d in sorted(cal["by_year"].items()):
        lines.append(
            f"| **{yr}** | {d['pv_tot']:,.0f} | {d['imp']:,.0f} | {d['exp']:,.0f} | "
            f"{d['spend']:,.0f} | {d['earn']:,.0f} | {d['avoid']:,.0f} | **{d['saved']:,.0f}** |"
        )
    lt = cal["lifetime"]
    lines.append(
        f"| **TOTAL** | **{lt['pv_tot']:,.0f}** | **{lt['imp']:,.0f}** | **{lt['exp']:,.0f}** | "
        f"**{lt['spend']:,.0f}** | **{lt['earn']:,.0f}** | **{lt['avoid']:,.0f}** | **{lt['saved']:,.0f}** |"
    )
    return "\n".join(lines)


def build_quarterly_markdown(cal: dict, currency: str) -> str:
    lines = [
        f"| Kvartal | Sol (kWh) | Køb (kWh) | Salg (kWh) | Eludgift ({currency}) | Salgsindtægt ({currency}) | Undgået ({currency}) | **Sparet i alt ({currency})** |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for q, d in sorted(cal["by_quarter"].items(), reverse=True):
        lines.append(
            f"| **{q}** | {d['pv_tot']:,.0f} | {d['imp']:,.0f} | {d['exp']:,.0f} | "
            f"{d['spend']:,.0f} | {d['earn']:,.0f} | {d['avoid']:,.0f} | **{d['saved']:,.0f}** |"
        )
    return "\n".join(lines)


def build_dashboard(cfg: dict, cal: dict) -> dict:
    ent = cfg["home_assistant"]["entities"]
    currency = cfg["system"].get("currency", "DKK")
    install_date = cfg["system"]["install_date"]
    price_area = cfg["system"]["price_area"]

    return {
        "version": 1,
        "minor_version": 1,
        "key": "lovelace.solar_economy",
        "data": {
            "config": {
                "title": "Solcelleøkonomi",
                "views": [
                    {
                        "title": "Overblik",
                        "path": "overblik",
                        "icon": "mdi:solar-power-variant",
                        "cards": [
                            {
                                "type": "grid",
                                "title": f"Livstid i alt (siden {install_date})",
                                "columns": 3,
                                "square": False,
                                "cards": [
                                    {"type": "tile", "entity": ent["solar_total_savings"], "name": "Sparet i alt", "color": "green"},
                                    {"type": "tile", "entity": ent["solar_avoided_cost"], "name": "Undgået elregning", "color": "teal"},
                                    {"type": "tile", "entity": ent["solar_export_earnings"], "name": "Salgsindtægt", "color": "amber"},
                                    {"type": "tile", "entity": ent["solar_grid_spend"], "name": "Købt el inkl. abo", "color": "deep-orange"},
                                    {"type": "tile", "entity": ent["solar_net_bill"], "name": "Netto eludgift", "color": "red"},
                                    {"type": "tile", "entity": ent["solar_total"], "name": "Solcelleproduktion", "color": "yellow"},
                                ],
                            },
                            {
                                "type": "grid",
                                "title": "Tilbagebetaling (ROI)",
                                "columns": 2,
                                "square": False,
                                "cards": [
                                    {
                                        "type": "gauge",
                                        "entity": "sensor.solar_roi_percent",
                                        "name": "Tilbagebetalt",
                                        "min": 0,
                                        "max": 100,
                                        "needle": True,
                                        "segments": [
                                            {"from": 0, "color": "#ef4444"},
                                            {"from": 33, "color": "#f59e0b"},
                                            {"from": 66, "color": "#84cc16"},
                                            {"from": 100, "color": "#22c55e"},
                                        ],
                                    },
                                    {
                                        "type": "entities",
                                        "entities": [
                                            {"entity": "sensor.solar_net_investment", "name": "Netto investering"},
                                            {"entity": ent["solar_total_savings"], "name": "Sparet i alt"},
                                            {"entity": "sensor.solar_roi_remaining", "name": "Mangler til break-even"},
                                            {"entity": "sensor.solar_roi_annual_average", "name": "Gns. sparet pr. år"},
                                            {"entity": "sensor.solar_roi_years_remaining", "name": "Estimeret resttid"},
                                            {"entity": "sensor.solar_roi_breakeven_date", "name": "Forventet break-even"},
                                            {"entity": "input_number.solar_system_gross_cost", "name": "Anlægspris (brutto)"},
                                            {"entity": "input_number.solar_tax_deduction_value", "name": "Skatteværdi fradrag"},
                                        ],
                                    },
                                ],
                            },
                            {
                                "type": "grid",
                                "columns": 2,
                                "square": False,
                                "cards": [
                                    {
                                        "type": "entities",
                                        "title": "I dag",
                                        "entities": [
                                            {"entity": "sensor.solar_total_savings_daily", "name": "Sparet i alt"},
                                            {"entity": "sensor.solar_avoided_cost_daily", "name": "Undgået elregning"},
                                            {"entity": "sensor.export_earnings_daily", "name": "Salgsindtægt"},
                                            {"entity": "sensor.grid_spend_daily", "name": "Købt el"},
                                            {"entity": "sensor.net_electricity_bill_daily", "name": "Netto elregning"},
                                        ],
                                    },
                                    {
                                        "type": "entities",
                                        "title": "Denne måned",
                                        "entities": [
                                            {"entity": "sensor.solar_total_savings_monthly", "name": "Sparet i alt"},
                                            {"entity": "sensor.solar_avoided_cost_monthly", "name": "Undgået elregning"},
                                            {"entity": "sensor.export_earnings_monthly", "name": "Salgsindtægt"},
                                            {"entity": "sensor.grid_spend_monthly", "name": "Købt el"},
                                            {"entity": "sensor.net_electricity_bill_monthly", "name": "Netto elregning"},
                                        ],
                                    },
                                    {
                                        "type": "entities",
                                        "title": "Dette kvartal",
                                        "entities": [
                                            {"entity": "sensor.solar_total_savings_quarterly", "name": "Sparet i alt"},
                                            {"entity": "sensor.solar_avoided_cost_quarterly", "name": "Undgået elregning"},
                                            {"entity": "sensor.export_earnings_quarterly", "name": "Salgsindtægt"},
                                            {"entity": "sensor.grid_spend_quarterly", "name": "Købt el"},
                                            {"entity": "sensor.net_electricity_bill_quarterly", "name": "Netto elregning"},
                                            {"entity": "sensor.solar_production_quarterly", "name": "Solcelleproduktion (kWh)"},
                                        ],
                                    },
                                    {
                                        "type": "entities",
                                        "title": "I år",
                                        "entities": [
                                            {"entity": "sensor.solar_total_savings_yearly", "name": "Sparet i alt"},
                                            {"entity": "sensor.solar_avoided_cost_yearly", "name": "Undgået elregning"},
                                            {"entity": "sensor.export_earnings_yearly", "name": "Salgsindtægt"},
                                            {"entity": "sensor.grid_spend_yearly", "name": "Købt el"},
                                            {"entity": "sensor.net_electricity_bill_yearly", "name": "Netto elregning"},
                                        ],
                                    },
                                ],
                            },
                            {
                                "type": "entities",
                                "title": f"Aktuelle elpriser ({price_area})",
                                "entities": [
                                    {"entity": ent["price_buy"], "name": "Købspris nu (inkl. moms & tariffer)"},
                                    {"entity": ent["price_sell"], "name": "Salgspris nu (overskudsstrøm)"},
                                    {"entity": "input_number.electricity_fixed_monthly_fee", "name": "Fast abonnement pr. md. (inkl. moms)"},
                                    {"entity": ent["price_today_min"], "name": "Laveste købspris i dag"},
                                    {"entity": ent["price_today_max"], "name": "Højeste købspris i dag"},
                                    {"entity": ent["battery_soc"], "name": "Batteri SoC"},
                                    {"entity": ent["autarky_total"], "name": "Selvforsyningsgrad (livstid)"},
                                    {"entity": ent["own_consumption_total"], "name": "Egetforbrug (livstid)"},
                                ],
                            },
                            {
                                "type": "custom:apexcharts-card",
                                "graph_span": "48h",
                                "span": {"start": "day"},
                                "now": {"show": True, "label": "Nu"},
                                "header": {"show": True, "title": "Elpris i dag & i morgen (kr/kWh inkl. moms)", "show_states": True},
                                "yaxis": [{"min": 0, "decimals": 2}],
                                "series": [
                                    {
                                        "entity": ent["price_daily"],
                                        "name": "Købspris",
                                        "type": "column",
                                        "color": "#3b82f6",
                                        "data_generator": (
                                            "const today = entity.attributes.raw_today || [];\n"
                                            "const tomorrow = entity.attributes.raw_tomorrow || [];\n"
                                            "return today.concat(tomorrow).map(e => [new Date(e.start).getTime(), e.value]);"
                                        ),
                                    }
                                ],
                            },
                        ],
                    },
                    {
                        "title": "Dag & Måned",
                        "path": "dag-maaned",
                        "icon": "mdi:chart-bar",
                        "cards": [
                            {
                                "type": "custom:apexcharts-card",
                                "graph_span": "30d",
                                "span": {"end": "day"},
                                "header": {"show": True, "title": f"Dag for dag — Sidste 30 dage ({currency})"},
                                "yaxis": [{"decimals": 0}],
                                "series": [
                                    {"entity": ent["solar_total_savings"], "name": f"Sparet i alt ({currency})", "type": "column", "color": "#22c55e", "statistics": {"type": "change", "period": "day", "align": "start"}},
                                    {"entity": ent["solar_export_earnings"], "name": f"Salgsindtægt ({currency})", "type": "column", "color": "#f59e0b", "statistics": {"type": "change", "period": "day", "align": "start"}},
                                    {"entity": ent["solar_grid_spend"], "name": f"Købt el ({currency})", "type": "column", "color": "#ef4444", "statistics": {"type": "change", "period": "day", "align": "start"}},
                                ],
                            },
                            {
                                "type": "custom:apexcharts-card",
                                "graph_span": "24month",
                                "span": {"end": "month"},
                                "header": {"show": True, "title": f"Måned for måned — Sidste 24 mdr. ({currency})"},
                                "yaxis": [{"decimals": 0}],
                                "series": [
                                    {"entity": ent["solar_total_savings"], "name": f"Sparet i alt ({currency})", "type": "column", "color": "#22c55e", "statistics": {"type": "change", "period": "month", "align": "start"}},
                                    {"entity": ent["solar_export_earnings"], "name": f"Salgsindtægt ({currency})", "type": "column", "color": "#f59e0b", "statistics": {"type": "change", "period": "month", "align": "start"}},
                                    {"entity": ent["solar_grid_spend"], "name": f"Købt el ({currency})", "type": "column", "color": "#ef4444", "statistics": {"type": "change", "period": "month", "align": "start"}},
                                ],
                            },
                            {
                                "type": "custom:apexcharts-card",
                                "graph_span": "24month",
                                "span": {"end": "month"},
                                "header": {"show": True, "title": "Månedlig energi — Sol, Køb & Salg (Sidste 24 mdr., kWh)"},
                                "yaxis": [{"decimals": 0}],
                                "series": [
                                    {"entity": ent["solar_total"], "name": "Solcelleproduktion (kWh)", "type": "column", "color": "#eab308", "statistics": {"type": "change", "period": "month", "align": "start"}},
                                    {"entity": ent["grid_import"], "name": "Køb fra net (kWh)", "type": "column", "color": "#3b82f6", "statistics": {"type": "change", "period": "month", "align": "start"}},
                                    {"entity": ent["grid_export"], "name": "Salg til net (kWh)", "type": "column", "color": "#a855f7", "statistics": {"type": "change", "period": "month", "align": "start"}},
                                ],
                            },
                        ],
                    },
                    {
                        "title": "Kvartal, År & Total",
                        "path": "kvartal-aar",
                        "icon": "mdi:calendar-range",
                        "cards": [
                            {
                                "type": "custom:apexcharts-card",
                                "graph_span": "64month",
                                "span": {"end": "month"},
                                "header": {"show": True, "title": f"Livstid måned for måned ({currency})"},
                                "yaxis": [{"decimals": 0}],
                                "series": [
                                    {"entity": ent["solar_total_savings"], "name": f"Sparet i alt ({currency})", "type": "column", "color": "#22c55e", "statistics": {"type": "change", "period": "month", "align": "start"}},
                                    {"entity": ent["solar_grid_spend"], "name": f"Købt el ({currency})", "type": "column", "color": "#ef4444", "statistics": {"type": "change", "period": "month", "align": "start"}},
                                ],
                            },
                            {"type": "markdown", "title": "Årlig opgørelse (+ Livstid)", "content": build_yearly_markdown(cal, currency)},
                            {"type": "markdown", "title": "Kvartalsvis opgørelse (Q1–Q4)", "content": build_quarterly_markdown(cal, currency)},
                        ],
                    },
                ],
            }
        },
    }


def patch_restore_state(restore_path: pathlib.Path, cfg: dict, cal: dict) -> None:
    rs = json.loads(restore_path.read_text(encoding="utf-8"))
    ent = cfg["home_assistant"]["entities"]
    currency = cfg["system"].get("currency", "DKK")
    lt = cal["lifetime"]
    cy = cal["current_year"]
    cq = cal["current_quarter"]
    cm = cal["current_month"]

    lt_map = {
        ent["solar_counterfactual_bill"]: round(lt["cf"], 4),
        ent["solar_grid_spend"]: round(lt["spend"], 4),
        ent["solar_export_earnings"]: round(lt["earn"], 4),
        ent["solar_avoided_cost"]: round(lt["avoid"], 2),
        ent["solar_total_savings"]: round(lt["saved"], 2),
        ent["solar_net_bill"]: round(lt["net"], 2),
    }

    um_map = {
        "sensor.grid_spend_yearly": (round(cy["spend"], 2), lt_map[ent["solar_grid_spend"]]),
        "sensor.grid_spend_quarterly": (round(cq["spend"], 2), lt_map[ent["solar_grid_spend"]]),
        "sensor.grid_spend_monthly": (round(cm["spend"], 2), lt_map[ent["solar_grid_spend"]]),
        "sensor.grid_spend_daily": (0.0, lt_map[ent["solar_grid_spend"]]),
        "sensor.export_earnings_yearly": (round(cy["earn"], 2), lt_map[ent["solar_export_earnings"]]),
        "sensor.export_earnings_quarterly": (round(cq["earn"], 2), lt_map[ent["solar_export_earnings"]]),
        "sensor.export_earnings_monthly": (round(cm["earn"], 2), lt_map[ent["solar_export_earnings"]]),
        "sensor.export_earnings_daily": (0.0, lt_map[ent["solar_export_earnings"]]),
        "sensor.solar_avoided_cost_yearly": (round(cy["avoid"], 2), lt_map[ent["solar_avoided_cost"]]),
        "sensor.solar_avoided_cost_quarterly": (round(cq["avoid"], 2), lt_map[ent["solar_avoided_cost"]]),
        "sensor.solar_avoided_cost_monthly": (round(cm["avoid"], 2), lt_map[ent["solar_avoided_cost"]]),
        "sensor.solar_avoided_cost_daily": (0.0, lt_map[ent["solar_avoided_cost"]]),
        "sensor.solar_total_savings_yearly": (round(cy["saved"], 2), lt_map[ent["solar_total_savings"]]),
        "sensor.solar_total_savings_quarterly": (round(cq["saved"], 2), lt_map[ent["solar_total_savings"]]),
        "sensor.solar_total_savings_monthly": (round(cm["saved"], 2), lt_map[ent["solar_total_savings"]]),
        "sensor.solar_total_savings_daily": (0.0, lt_map[ent["solar_total_savings"]]),
        "sensor.net_electricity_bill_yearly": (round(cy["net"], 2), lt_map[ent["solar_net_bill"]]),
        "sensor.net_electricity_bill_quarterly": (round(cq["net"], 2), lt_map[ent["solar_net_bill"]]),
        "sensor.net_electricity_bill_monthly": (round(cm["net"], 2), lt_map[ent["solar_net_bill"]]),
        "sensor.net_electricity_bill_daily": (0.0, lt_map[ent["solar_net_bill"]]),
        "sensor.solar_production_quarterly": (round(cq["pv_tot"], 2), None),
        "sensor.grid_import_quarterly": (round(cq["imp"], 2), None),
        "sensor.grid_export_quarterly": (round(cq["exp"], 2), None),
        "sensor.home_consumption_quarterly": (round(cq["home"], 2), None),
    }

    now_iso = datetime.now(timezone.utc).isoformat()
    for item in rs.get("data", []):
        st = item.get("state", {})
        eid = st.get("entity_id")
        if eid in lt_map:
            val = lt_map[eid]
            st["state"] = str(val)
            st["last_updated"] = now_iso
            st["last_changed"] = now_iso
            if isinstance(item.get("extra_data"), dict):
                item["extra_data"]["native_value"] = val
            else:
                item["extra_data"] = {"native_value": val, "native_unit_of_measurement": currency}
        elif eid in um_map:
            val, src_val = um_map[eid]
            st["state"] = str(val)
            if src_val is not None:
                st.setdefault("attributes", {})["last_valid_state"] = str(src_val)
            ed = item.setdefault("extra_data", {})
            if isinstance(ed, dict):
                ed["native_value"] = {"__type": "<class 'decimal.Decimal'>", "decimal_str": str(val)}
                if src_val is not None:
                    ed["last_valid_state"] = str(src_val)
                ed.setdefault("status", "collecting")

    restore_path.write_text(json.dumps(rs, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Calibrated {restore_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate Solcelleøkonomi dashboard & optionally patch HA storage.")
    parser.add_argument("--config", help="Path to config.yaml")
    parser.add_argument("--out-dashboard", default="data/lovelace.solar_economy", help="Output path for dashboard storage JSON")
    parser.add_argument("--restore-state", help="Optional path to stopped .storage/core.restore_state to calibrate")
    parser.add_argument("--lovelace-dashboards", help="Optional path to stopped .storage/lovelace_dashboards to register dashboard")
    args = parser.parse_args()

    cfg = load_config(args.config)
    data_dir = ensure_data_dir()
    cal = json.loads((data_dir / "calibration_summary.json").read_text(encoding="utf-8"))

    out_dash = pathlib.Path(args.out_dashboard)
    out_dash.parent.mkdir(parents=True, exist_ok=True)
    out_dash.write_text(json.dumps(build_dashboard(cfg, cal), indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Wrote dashboard JSON -> {out_dash}")

    if args.restore_state:
        patch_restore_state(pathlib.Path(args.restore_state), cfg, cal)

    if args.lovelace_dashboards:
        dbp = pathlib.Path(args.lovelace_dashboards)
        dbs = json.loads(dbp.read_text(encoding="utf-8"))
        items = [it for it in dbs.setdefault("data", {}).setdefault("items", []) if it.get("id") != "solar_economy"]
        items.append({
            "id": "solar_economy",
            "icon": "mdi:solar-power-variant",
            "title": "Solcelleøkonomi",
            "url_path": "solar-economy",
            "require_admin": False,
            "show_in_sidebar": True,
            "mode": "storage",
        })
        dbs["data"]["items"] = items
        dbp.write_text(json.dumps(dbs, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Registered solar_economy in {dbp}")


if __name__ == "__main__":
    main()
