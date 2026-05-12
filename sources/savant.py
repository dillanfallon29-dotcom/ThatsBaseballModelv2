"""Baseball Savant — public CSV endpoints for Statcast-derived leaderboards.

We pull season leaderboards once per refresh and look up each pitcher in the
resulting DataFrame, rather than calling the API per pitcher.
"""

from __future__ import annotations

import io
from functools import lru_cache
from typing import Optional

import pandas as pd
import requests


TIMEOUT = 30
UA = {"User-Agent": "Mozilla/5.0 (mlb_tonight.py)"}


def _csv(url: str, params: dict) -> pd.DataFrame:
    resp = requests.get(url, params=params, timeout=TIMEOUT, headers=UA)
    resp.raise_for_status()
    return pd.read_csv(io.StringIO(resp.text))


@lru_cache(maxsize=4)
def expected_stats_pitchers(season: int) -> pd.DataFrame:
    """xERA, xwOBA, xBA, xSLG for every qualifying pitcher in the given season."""
    return _csv(
        "https://baseballsavant.mlb.com/leaderboard/expected_statistics",
        {
            "type": "pitcher",
            "year": season,
            "player_type": "pitcher",
            "min_pa": "1",
            "csv": "true",
        },
    )


@lru_cache(maxsize=4)
def pitch_arsenal_pitchers(season: int) -> pd.DataFrame:
    """Pitch-mix data (pitch type, usage %, velocity, whiff%, run value) per pitcher."""
    return _csv(
        "https://baseballsavant.mlb.com/leaderboard/pitch-arsenal-stats",
        {
            "type": "pitcher",
            "year": season,
            "min": "1",
            "csv": "true",
        },
    )


@lru_cache(maxsize=4)
def pitch_arsenal_batters(season: int) -> pd.DataFrame:
    """Batter performance by pitch type (BA, SLG, wOBA, whiff% etc. against each pitch)."""
    return _csv(
        "https://baseballsavant.mlb.com/leaderboard/pitch-arsenal-stats",
        {
            "type": "batter",
            "year": season,
            "min": "1",
            "csv": "true",
        },
    )


def clear_cache() -> None:
    expected_stats_pitchers.cache_clear()
    pitch_arsenal_pitchers.cache_clear()
    pitch_arsenal_batters.cache_clear()


def lookup_expected(df: pd.DataFrame, pitcher_id: int) -> dict:
    """Pluck the row for one pitcher out of the expected-stats DataFrame."""
    if df is None or df.empty or pitcher_id is None:
        return {}
    id_col = "player_id" if "player_id" in df.columns else "playerid"
    if id_col not in df.columns:
        return {}
    row = df[df[id_col] == pitcher_id]
    if row.empty:
        return {}
    r = row.iloc[0]

    def _f(name: str):
        if name not in df.columns:
            return None
        v = r[name]
        try:
            return float(v) if pd.notna(v) else None
        except (TypeError, ValueError):
            return None

    return {
        "xera": _f("xera"),
        "xwoba": _f("est_woba"),
        "xba": _f("est_ba"),
        "xslg": _f("est_slg"),
        "era_minus_xera": _f("era_minus_xera_diff"),
    }


def lookup_arsenal(df: pd.DataFrame, pitcher_id: int, top_n: Optional[int] = None) -> list[dict]:
    """Return all of the pitcher's pitches, sorted by usage. Pass top_n to limit."""
    if df is None or df.empty or pitcher_id is None:
        return []
    id_col = "player_id" if "player_id" in df.columns else "pitcher"
    if id_col not in df.columns:
        return []
    sub = df[df[id_col] == pitcher_id]
    if sub.empty:
        return []

    usage_col = next((c for c in ("pitch_usage", "pitch_pct", "pitches") if c in sub.columns), None)
    if usage_col:
        sub = sub.sort_values(usage_col, ascending=False)

    rows = sub if top_n is None else sub.head(top_n)
    out: list[dict] = []
    for _, r in rows.iterrows():
        out.append({
            "type": r.get("pitch_name") or r.get("pitch_type") or "",
            "usage_pct": _safe_pct(r.get(usage_col)) if usage_col else None,
            "velocity": _safe_num(r.get("velocity") if "velocity" in sub.columns else r.get("avg_speed")),
            "whiff_pct": _safe_pct(r.get("whiff_percent") if "whiff_percent" in sub.columns else r.get("whiff_pct")),
            "run_value_per_100": _safe_num(r.get("run_value_per_100") if "run_value_per_100" in sub.columns else None),
        })
    return out


def lookup_batter_pitch_stats(df: pd.DataFrame, batter_id: int) -> dict:
    """Return {pitch_type: {ba, slg, woba, whiff_pct, k_pct, pa}} for one batter."""
    if df is None or df.empty or batter_id is None:
        return {}
    id_col = "player_id" if "player_id" in df.columns else "batter"
    if id_col not in df.columns:
        return {}
    sub = df[df[id_col] == batter_id]
    if sub.empty:
        return {}
    out: dict = {}
    for _, r in sub.iterrows():
        ptype = r.get("pitch_type") or r.get("pitch_name") or ""
        if not ptype:
            continue
        out[str(ptype).upper()] = {
            "ba": _safe_num(r.get("ba")),
            "slg": _safe_num(r.get("slg")),
            "woba": _safe_num(r.get("woba")),
            "whiff_pct": _safe_pct(r.get("whiff_percent")),
            "k_pct": _safe_pct(r.get("k_percent")),
            "pa": _safe_num(r.get("pa")),
            "pitches": _safe_num(r.get("pitches")),
            "pitch_name": r.get("pitch_name") or "",
        }
    return out


def matchup_avg_vs_arsenal(batter_pitch_stats: dict, pitcher_arsenal: list[dict]) -> dict:
    """
    Weighted batter AVG vs a specific pitcher's arsenal.

    batter_pitch_stats: dict produced by lookup_batter_pitch_stats
    pitcher_arsenal:    list of {type, usage_pct, ...} from lookup_arsenal

    Returns: {'ba': weighted_avg, 'slg': weighted_slg, 'pitches_covered_pct': float}
    The covered % shows how much of the pitcher's mix we had batter data for; low
    coverage = unreliable weighted average.
    """
    if not batter_pitch_stats or not pitcher_arsenal:
        return {}
    ba_num = ba_den = 0.0
    slg_num = slg_den = 0.0
    covered = 0.0
    total_usage = 0.0
    for pitch in pitcher_arsenal:
        usage = pitch.get("usage_pct") or 0.0
        if not usage or usage <= 0:
            continue
        total_usage += usage
        # Pitcher arsenal records the pitch by full name; the batter table keys by
        # abbreviation. We try both forms.
        candidates = [
            (pitch.get("type") or "").upper(),
            _name_to_abbrev(pitch.get("type") or ""),
        ]
        match = next(
            (batter_pitch_stats[c] for c in candidates if c and c in batter_pitch_stats),
            None,
        )
        if not match:
            continue
        covered += usage
        ba = match.get("ba")
        slg = match.get("slg")
        if ba is not None:
            ba_num += ba * usage
            ba_den += usage
        if slg is not None:
            slg_num += slg * usage
            slg_den += usage
    out: dict = {}
    if ba_den > 0:
        out["ba"] = ba_num / ba_den
    if slg_den > 0:
        out["slg"] = slg_num / slg_den
    out["pitches_covered_pct"] = (covered / total_usage * 100) if total_usage else 0.0
    return out


_PITCH_NAME_TO_ABBREV = {
    "4-SEAM FASTBALL": "FF",
    "4-SEAMER": "FF",
    "FOUR-SEAM FASTBALL": "FF",
    "SINKER": "SI",
    "2-SEAM FASTBALL": "SI",
    "TWO-SEAM FASTBALL": "SI",
    "CUTTER": "FC",
    "SLIDER": "SL",
    "SWEEPER": "ST",
    "CURVEBALL": "CU",
    "KNUCKLE CURVE": "KC",
    "SLURVE": "SV",
    "CHANGEUP": "CH",
    "SPLITTER": "FS",
    "SPLIT-FINGER": "FS",
    "FORKBALL": "FO",
    "KNUCKLEBALL": "KN",
    "SCREWBALL": "SC",
    "EEPHUS": "EP",
}


def _name_to_abbrev(name: str) -> str:
    return _PITCH_NAME_TO_ABBREV.get((name or "").upper(), (name or "").upper())


def _safe_num(v):
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _safe_pct(v):
    n = _safe_num(v)
    if n is None:
        return None
    return n if n > 1 else n * 100
