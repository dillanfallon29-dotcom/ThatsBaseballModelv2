"""StatMuse best-effort scrape for cross-validation against MLB StatsAPI."""

from __future__ import annotations

import math
import re

import requests
from bs4 import BeautifulSoup


BASE = "https://www.statmuse.com/mlb/ask"
TIMEOUT = 15
UA = {"User-Agent": "Mozilla/5.0 (mlb_tonight.py)"}

ERA_TOLERANCE = 0.02
KBB_TOLERANCE = 0.05


def _slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def fetch_pitcher(name: str) -> dict:
    out: dict = {}
    if not name:
        return out
    url = f"{BASE}/{_slugify(name)}-pitching-stats-this-season"
    out["_url"] = url
    try:
        resp = requests.get(url, timeout=TIMEOUT, headers=UA)
        resp.raise_for_status()
    except requests.RequestException as exc:
        out["_error"] = f"{type(exc).__name__}: {exc}"
        return out

    soup = BeautifulSoup(resp.text, "html.parser")
    parts: list[str] = []
    for sel in (".nlg-answer", ".answer", "h1", "h2"):
        for node in soup.select(sel):
            parts.append(node.get_text(" ", strip=True))
    for table in soup.select("table"):
        parts.append(table.get_text(" ", strip=True))
    blob = " | ".join(p for p in parts if p)
    out["_raw"] = blob

    m = re.search(r"\b(\d{1,2}\.\d{2})\s*ERA\b", blob, re.IGNORECASE)
    if not m:
        m = re.search(r"\bERA\b[^0-9]{0,15}(\d{1,2}\.\d{2})", blob, re.IGNORECASE)
    if m:
        try:
            out["era"] = float(m.group(1))
        except ValueError:
            pass

    m = re.search(r"\b(\d{1,2})\s*[-–]\s*(\d{1,2})\b", blob)
    if m:
        out["record"] = f"{int(m.group(1))}-{int(m.group(2))}"

    m = re.search(r"K/BB[^0-9]{0,10}(\d+\.\d+)", blob, re.IGNORECASE)
    if m:
        try:
            out["k_bb"] = float(m.group(1))
        except ValueError:
            pass

    m = re.search(r"\b(\d{2})\s*years?\s*old\b", blob, re.IGNORECASE)
    if m:
        out["age"] = int(m.group(1))

    return out


def cross_validate(pitcher_name: str, api_era, api_record, api_age, api_kbb,
                   sm: dict, log_lines: list[str]) -> None:
    if "_error" in sm:
        log_lines.append(f"{pitcher_name} | statmuse_fetch_failed | {sm['_error']}")
        return

    def note(metric, api_val, sm_val):
        log_lines.append(f"{pitcher_name} | {metric} | api={api_val} | statmuse={sm_val}")

    if "era" in sm and sm["era"] is not None and api_era is not None:
        if abs(sm["era"] - api_era) > ERA_TOLERANCE:
            note("era", api_era, sm["era"])
    if "record" in sm and api_record:
        if sm["record"] != api_record:
            note("w_l", api_record, sm["record"])
    if "age" in sm and api_age is not None:
        if sm["age"] != api_age:
            note("age", api_age, sm["age"])
    if "k_bb" in sm and sm["k_bb"] is not None and api_kbb is not None and math.isfinite(api_kbb):
        if abs(sm["k_bb"] - api_kbb) > KBB_TOLERANCE:
            note("k_bb", round(api_kbb, 2), sm["k_bb"])
