"""UmpScorecards best-effort scrape — daily home plate umpire + season tendencies.

The site renders data client-side from an undocumented JSON endpoint. We try
that endpoint first; if it fails we fall back to scraping the rendered HTML
on the public games page. RotoWire (sources/rotowire.py) is the more reliable
source for *who* is umping a given game; this module adds the tendency stats.
"""

from __future__ import annotations

import json
from datetime import date
from typing import Optional

import requests
from bs4 import BeautifulSoup


API_BASE = "https://api.umpscorecards.com"
HTML_BASE = "https://umpscorecards.com"
TIMEOUT = 20
UA = {"User-Agent": "Mozilla/5.0 (mlb_tonight.py) bot"}


def fetch_assignments(target: date) -> dict[str, dict]:
    """Return {matchup_key: {umpire_name, accuracy, consistency, runs_impact}}.

    matchup_key is best-effort — caller should do substring matching.
    """
    out: dict[str, dict] = {}
    # try public JSON-ish endpoints that the site itself hits
    candidates = [
        f"{API_BASE}/games?date_min={target.isoformat()}&date_max={target.isoformat()}",
        f"{API_BASE}/games/?date_min={target.isoformat()}&date_max={target.isoformat()}",
        f"{HTML_BASE}/api/games?date_min={target.isoformat()}&date_max={target.isoformat()}",
    ]
    for url in candidates:
        try:
            resp = requests.get(url, timeout=TIMEOUT, headers=UA)
            if resp.ok and resp.headers.get("content-type", "").startswith("application/json"):
                data = resp.json()
                parsed = _parse_games_json(data)
                if parsed:
                    return parsed
        except (requests.RequestException, json.JSONDecodeError):
            continue
    # HTML fallback
    try:
        resp = requests.get(f"{HTML_BASE}/data/games", timeout=TIMEOUT, headers=UA)
        resp.raise_for_status()
        return _parse_games_html(resp.text)
    except requests.RequestException:
        return out


def fetch_umpire_season(umpire_name: str) -> dict:
    """Return season tendency stats for a given umpire, best-effort."""
    if not umpire_name:
        return {}
    slug = umpire_name.lower().replace(" ", "-")
    try:
        resp = requests.get(f"{HTML_BASE}/umpires/{slug}", timeout=TIMEOUT, headers=UA)
        if not resp.ok:
            return {}
    except requests.RequestException:
        return {}
    soup = BeautifulSoup(resp.text, "html.parser")
    text = soup.get_text(" ", strip=True)
    out: dict = {}
    import re
    m = re.search(r"Accuracy[^0-9]{0,15}(\d{1,3}\.\d)", text)
    if m: out["accuracy_pct"] = float(m.group(1))
    m = re.search(r"Consistency[^0-9]{0,15}(\d{1,3}\.\d)", text)
    if m: out["consistency_pct"] = float(m.group(1))
    m = re.search(r"Favor[^0-9]{0,15}([+\-]?\d+\.\d+)", text)
    if m: out["favor_runs"] = float(m.group(1))
    return out


def _parse_games_json(data) -> dict[str, dict]:
    games = data if isinstance(data, list) else data.get("games", [])
    out: dict[str, dict] = {}
    for g in games:
        home = (g.get("home_team") or g.get("home") or "").upper()
        away = (g.get("away_team") or g.get("away") or "").upper()
        if not (home and away):
            continue
        key = f"{away}@{home}"
        out[key] = {
            "umpire_name": g.get("umpire") or g.get("umpire_name") or "",
            "accuracy_pct": _num(g.get("accuracy")),
            "consistency_pct": _num(g.get("consistency")),
            "favor_runs": _num(g.get("favor") or g.get("favor_runs")),
        }
    return out


def _parse_games_html(html: str) -> dict[str, dict]:
    # The site is mostly client-rendered. If there's a Next.js __NEXT_DATA__
    # blob in the page we can lift the JSON out of it.
    soup = BeautifulSoup(html, "html.parser")
    blob = soup.find("script", id="__NEXT_DATA__")
    if not blob or not blob.string:
        return {}
    try:
        data = json.loads(blob.string)
    except json.JSONDecodeError:
        return {}
    # Walk into the props for games (path varies by deploy)
    def _walk(node):
        if isinstance(node, dict):
            if "games" in node and isinstance(node["games"], list):
                return node["games"]
            for v in node.values():
                r = _walk(v)
                if r:
                    return r
        elif isinstance(node, list):
            for v in node:
                r = _walk(v)
                if r:
                    return r
        return None
    games = _walk(data) or []
    return _parse_games_json(games)


def _num(v) -> Optional[float]:
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None
