"""Shared configuration & path helpers for ha-dk-solar-economy."""

from __future__ import annotations

import pathlib
import sys
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = REPO_ROOT / "config.yaml"
DATA_DIR = REPO_ROOT / "data"


def load_config(path: pathlib.Path | str | None = None) -> dict[str, Any]:
    cfg_path = pathlib.Path(path) if path else DEFAULT_CONFIG_PATH
    if not cfg_path.is_file():
        print(
            f"Error: Configuration file not found: {cfg_path}\n"
            f"Copy config.example.yaml to config.yaml and fill in your values first.",
            file=sys.stderr,
        )
        sys.exit(1)
    with cfg_path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def get_tz(cfg: dict[str, Any]) -> ZoneInfo:
    return ZoneInfo(cfg["system"].get("timezone", "Europe/Copenhagen"))


def parse_iso_date(s: str) -> date:
    return date.fromisoformat(s)


def lookup_dated_value(entries: list[dict[str, Any]], d: date, key: str, default: float = 0.0) -> float:
    val = default
    for item in entries:
        d1 = date.fromisoformat(item["from"])
        d2 = date.fromisoformat(item["to"])
        if d1 <= d <= d2:
            val = float(item[key])
    return val


def ensure_data_dir() -> pathlib.Path:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    return DATA_DIR
