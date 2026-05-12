"""RotoWire daily-lineups scrape — projected lineups, weather sidebar, umpire.

This is a best-effort scrape. RotoWire is free and doesn't require login but
the page markup can change; degrade gracefully and log mismatches.
"""

from __future__ import annotations

import re
from datetime import date

import requests
from bs4 import BeautifulSoup


URL = "https://www.rotowire.com/baseball/daily-lineups.php"
TIMEOUT = 20
UA = {"User-Agent": "Mozilla/5.0 (mlb_tonight.py) bot"}


def fetch_lineups(target: date) -> dict[str, dict]:
    """Return {matchup_key: {away_lineup, home_lineup, weather, umpire, confirmed}}.

    matchup_key is "AWAY_ABBR@HOME_ABBR" (uppercase). If team names differ
    between RotoWire and MLB API, the orchestrator does the matching by
    substring.
    """
    params = {}
    if target:
        params["date"] = target.isoformat()
    resp = requests.get(URL, params=params, timeout=TIMEOUT, headers=UA)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    out: dict[str, dict] = {}
    for card in soup.select(".lineup, .lineup__main, [class*='lineup-card']"):
        away_team = _team_name(card, "is-visit")
        home_team = _team_name(card, "is-home")
        if not (away_team and home_team):
            continue
        key = f"{away_team}@{home_team}".upper()
        confirmed = bool(card.select_one(".lineup__status.is-confirmed, .lineup__umpire"))
        record = {
            "away_team": away_team,
            "home_team": home_team,
            "away_lineup": _lineup_names(card, "is-visit"),
            "home_lineup": _lineup_names(card, "is-home"),
            "umpire": _umpire(card),
            "weather": _weather(card),
            "confirmed": confirmed,
        }
        out[key] = record
    return out


def _team_name(card, side_class: str) -> str:
    el = card.select_one(f".lineup__team.{side_class} .lineup__abbr")
    if el:
        return el.get_text(strip=True)
    el = card.select_one(f".lineup__team.{side_class}")
    return el.get_text(" ", strip=True).split()[0] if el else ""


def _lineup_names(card, side_class: str) -> list[str]:
    ul = card.select_one(f".lineup__list.{side_class}")
    if not ul:
        return []
    names: list[str] = []
    for li in ul.select("li.lineup__player"):
        a = li.select_one("a")
        if a:
            n = a.get_text(strip=True)
            if n:
                names.append(n)
    return names


def _umpire(card) -> str:
    el = card.select_one(".lineup__umpire, .lineup__umpire-name")
    if not el:
        return ""
    text = el.get_text(" ", strip=True)
    m = re.search(r"(?:Umpire|Ump|HP|Plate)[:\s]+([A-Z][A-Za-z\-' ]+)", text)
    if m:
        return m.group(1).strip()
    return text.replace("Umpire:", "").replace("HP Umpire:", "").strip()


def _weather(card) -> dict:
    el = card.select_one(".lineup__weather, .weather-text")
    if not el:
        return {}
    text = el.get_text(" ", strip=True)
    out = {"summary": text}
    m = re.search(r"(\d{1,3})\s*°", text)
    if m:
        out["temp_f"] = int(m.group(1))
    m = re.search(r"(\d{1,2})\s*mph\s+([A-Z]{1,3})", text, re.IGNORECASE)
    if m:
        out["wind_speed_mph"] = int(m.group(1))
        out["wind_dir"] = m.group(2).upper()
    return out
