"""FanGraphs season stats via pybaseball.

One call returns the full league pitcher leaderboard (~700 rows, 100+ columns).
We pluck individual pitchers out of it by name. pybaseball has its own internal
caching so repeat calls in the same day are fast.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Optional

import pandas as pd

try:
    from pybaseball import pitching_stats as _pitching_stats
    from pybaseball import team_pitching as _team_pitching
    from pybaseball import team_batting as _team_batting
    from pybaseball import cache as _pb_cache
    _pb_cache.enable()
    _AVAILABLE = True
except Exception as exc:  # pragma: no cover
    _AVAILABLE = False
    _IMPORT_ERROR = str(exc)


def available() -> bool:
    return _AVAILABLE


@lru_cache(maxsize=4)
def pitching_leaderboard(season: int) -> pd.DataFrame:
    if not _AVAILABLE:
        return pd.DataFrame()
    try:
        return _pitching_stats(season, season, qual=1)
    except Exception:
        return pd.DataFrame()


@lru_cache(maxsize=4)
def team_pitching(season: int) -> pd.DataFrame:
    if not _AVAILABLE:
        return pd.DataFrame()
    try:
        return _team_pitching(season, season)
    except Exception:
        return pd.DataFrame()


@lru_cache(maxsize=4)
def team_batting(season: int) -> pd.DataFrame:
    if not _AVAILABLE:
        return pd.DataFrame()
    try:
        return _team_batting(season, season)
    except Exception:
        return pd.DataFrame()


def clear_cache() -> None:
    pitching_leaderboard.cache_clear()
    team_pitching.cache_clear()
    team_batting.cache_clear()


def lookup_pitcher(df: pd.DataFrame, full_name: str) -> dict:
    """Return enriched pitcher stats by fuzzy-matching name."""
    if df is None or df.empty or not full_name:
        return {}
    name_col = next((c for c in ("Name", "name", "NameASCII") if c in df.columns), None)
    if not name_col:
        return {}
    row = df[df[name_col].astype(str).str.casefold() == full_name.casefold()]
    if row.empty:
        # try last-name fuzzy as fallback
        last = full_name.split()[-1].casefold() if full_name else ""
        if last:
            row = df[df[name_col].astype(str).str.casefold().str.endswith(" " + last)]
        if row.empty:
            return {}
    r = row.iloc[0]

    def f(*candidates: str) -> Optional[float]:
        for c in candidates:
            if c in df.columns:
                v = r[c]
                try:
                    if pd.notna(v):
                        return float(v)
                except (TypeError, ValueError):
                    pass
        return None

    return {
        "fip": f("FIP"),
        "xfip": f("xFIP"),
        "siera": f("SIERA"),
        "whip": f("WHIP"),
        "k_per_9": f("K/9"),
        "bb_per_9": f("BB/9"),
        "hr_per_9": f("HR/9"),
        "babip_against": f("BABIP"),
        "lob_pct": f("LOB%", "LOB_pct"),
        "gb_pct": f("GB%", "GB_pct"),
        "hard_pct": f("Hard%", "HardHit%"),
        "barrel_pct": f("Barrel%"),
        "war": f("WAR"),
        "ip": f("IP"),
    }


def lookup_team(df: pd.DataFrame, team_name: str) -> dict:
    if df is None or df.empty or not team_name:
        return {}
    name_col = next((c for c in ("Team", "team", "TeamName") if c in df.columns), None)
    if not name_col:
        return {}
    # MLB team names like "New York Yankees"; FanGraphs sometimes uses "NYY". Try both.
    candidates = {team_name.casefold(), _to_abbrev(team_name).casefold()}
    row = df[df[name_col].astype(str).str.casefold().isin(candidates)]
    if row.empty:
        return {}
    r = row.iloc[0]

    def f(*cols: str) -> Optional[float]:
        for c in cols:
            if c in df.columns:
                v = r[c]
                try:
                    if pd.notna(v):
                        return float(v)
                except (TypeError, ValueError):
                    pass
        return None

    return {
        "era": f("ERA"),
        "fip": f("FIP"),
        "whip": f("WHIP"),
        "war": f("WAR"),
        "wrc_plus": f("wRC+"),
        "woba": f("wOBA"),
        "ops": f("OPS"),
        "runs": f("R"),
    }


def _to_abbrev(team_name: str) -> str:
    table = {
        "Arizona Diamondbacks": "ARI", "Atlanta Braves": "ATL", "Baltimore Orioles": "BAL",
        "Boston Red Sox": "BOS", "Chicago Cubs": "CHC", "Chicago White Sox": "CHW",
        "Cincinnati Reds": "CIN", "Cleveland Guardians": "CLE", "Colorado Rockies": "COL",
        "Detroit Tigers": "DET", "Houston Astros": "HOU", "Kansas City Royals": "KCR",
        "Los Angeles Angels": "LAA", "Los Angeles Dodgers": "LAD", "Miami Marlins": "MIA",
        "Milwaukee Brewers": "MIL", "Minnesota Twins": "MIN", "New York Mets": "NYM",
        "New York Yankees": "NYY", "Athletics": "OAK", "Philadelphia Phillies": "PHI",
        "Pittsburgh Pirates": "PIT", "San Diego Padres": "SDP", "San Francisco Giants": "SFG",
        "Seattle Mariners": "SEA", "St. Louis Cardinals": "STL", "Tampa Bay Rays": "TBR",
        "Texas Rangers": "TEX", "Toronto Blue Jays": "TOR", "Washington Nationals": "WSN",
    }
    return table.get(team_name, team_name)
