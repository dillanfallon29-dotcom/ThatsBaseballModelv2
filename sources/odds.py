"""The Odds API client — MLB moneyline, run line (spreads), totals."""

from __future__ import annotations

import os
from typing import Optional

import requests


BASE = "https://api.the-odds-api.com/v4"
TIMEOUT = 15
UA = {"User-Agent": "Mozilla/5.0 (mlb_tonight.py)"}


class OddsError(Exception):
    pass


def fetch_mlb_odds(
    api_key: Optional[str] = None,
    regions: str = "us",
    markets: str = "h2h,spreads,totals",
    bookmakers: Optional[str] = None,
) -> list[dict]:
    key = api_key or os.environ.get("ODDS_API_KEY", "").strip()
    if not key:
        raise OddsError("ODDS_API_KEY not set")

    params = {
        "apiKey": key,
        "regions": regions,
        "markets": markets,
        "oddsFormat": "american",
        "dateFormat": "iso",
    }
    if bookmakers:
        params["bookmakers"] = bookmakers

    resp = requests.get(
        f"{BASE}/sports/baseball_mlb/odds",
        params=params,
        timeout=TIMEOUT,
        headers=UA,
    )
    if resp.status_code == 401:
        raise OddsError("Invalid ODDS_API_KEY")
    if resp.status_code == 429:
        raise OddsError("Odds API quota exceeded (free tier = 500 credits/mo)")
    resp.raise_for_status()
    return resp.json()


def summarize_for_game(odds_list: list[dict], home_team: str, away_team: str) -> dict:
    """Find the game in the odds list and pick a representative price per market."""
    if not odds_list:
        return {}
    home_cf = home_team.casefold()
    away_cf = away_team.casefold()
    for game in odds_list:
        h = (game.get("home_team") or "").casefold()
        a = (game.get("away_team") or "").casefold()
        if (h == home_cf and a == away_cf) or (h in home_cf or home_cf in h) and (a in away_cf or away_cf in a):
            return _summarize_one_game(game, home_team, away_team)
    # fall back to substring match
    for game in odds_list:
        h = (game.get("home_team") or "").casefold()
        a = (game.get("away_team") or "").casefold()
        if home_cf.split()[-1] in h and away_cf.split()[-1] in a:
            return _summarize_one_game(game, home_team, away_team)
    return {}


def _summarize_one_game(game: dict, home_team: str, away_team: str) -> dict:
    out = {"book_count": len(game.get("bookmakers", []))}
    h2h_home, h2h_away = [], []
    spread_home_pts, spread_away_pts = [], []
    spread_home_price, spread_away_price = [], []
    total_points, total_over_price, total_under_price = [], [], []

    for book in game.get("bookmakers", []):
        for market in book.get("markets", []):
            key = market.get("key")
            outcomes = market.get("outcomes") or []
            if key == "h2h":
                for o in outcomes:
                    if (o.get("name") or "").casefold() == home_team.casefold():
                        h2h_home.append(o.get("price"))
                    elif (o.get("name") or "").casefold() == away_team.casefold():
                        h2h_away.append(o.get("price"))
            elif key == "spreads":
                for o in outcomes:
                    nm = (o.get("name") or "").casefold()
                    pt = o.get("point")
                    pr = o.get("price")
                    if nm == home_team.casefold():
                        spread_home_pts.append(pt); spread_home_price.append(pr)
                    elif nm == away_team.casefold():
                        spread_away_pts.append(pt); spread_away_price.append(pr)
            elif key == "totals":
                for o in outcomes:
                    nm = (o.get("name") or "").lower()
                    pt = o.get("point")
                    pr = o.get("price")
                    if "over" in nm:
                        total_points.append(pt); total_over_price.append(pr)
                    elif "under" in nm:
                        total_under_price.append(pr)

    out["moneyline_home"] = _median(h2h_home)
    out["moneyline_away"] = _median(h2h_away)
    out["run_line_home_pts"] = _median(spread_home_pts)
    out["run_line_home_price"] = _median(spread_home_price)
    out["run_line_away_pts"] = _median(spread_away_pts)
    out["run_line_away_price"] = _median(spread_away_price)
    out["total"] = _median(total_points)
    out["total_over_price"] = _median(total_over_price)
    out["total_under_price"] = _median(total_under_price)
    return out


def _median(xs: list) -> Optional[float]:
    vals = [x for x in xs if x is not None]
    if not vals:
        return None
    vals = sorted(vals)
    n = len(vals)
    if n % 2:
        return float(vals[n // 2])
    return (vals[n // 2 - 1] + vals[n // 2]) / 2
