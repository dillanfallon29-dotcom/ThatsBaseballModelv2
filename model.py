"""
MLB game prediction model.

A multiplicative run-expectancy model with transparent factor breakdown. No
training data needed — coefficients are grounded in published sabermetric
relationships and league baselines.

Inputs (per game record built by slate.py):
  - team offensive quality       (wRC+, falls back to OPS-derived index)
  - opposing starter quality      (xERA preferred, ERA fallback, IP-weighted)
  - opposing bullpen quality      (team ERA, used for the late-inning portion)
  - park run factor               (static table in ballparks.py)
  - park HR factor                (for total-runs nudge)
  - weather                       (temperature; wind effect deferred to v2)
  - home-field advantage          (small constant)
  - umpire run favor              (UmpScorecards `favor_runs`)

Outputs added to record:
  pred_runs_home, pred_runs_away, pred_total, pred_margin
  pred_home_win_pct, pred_away_win_pct
  pred_over_pct, pred_under_pct
  pred_cover_home_pct          (probability home covers -1.5)
  pred_cover_away_pct          (probability away covers +1.5)
  edge_ml_home_pct, edge_ml_away_pct
  edge_total_over_pct, edge_total_under_pct
  edge_run_line_home_pct, edge_run_line_away_pct
  pred_factors_home, pred_factors_away   (nested dicts: per-factor contribution)
  pred_recommendation                     (string summary of best edge)
"""

from __future__ import annotations

import math
from typing import Optional

import ballparks


LEAGUE_AVG_RUNS = 4.45              # MLB-wide per-team-per-game (last 5 seasons)
LEAGUE_AVG_ERA = 4.20
RUN_DIFF_SD = 4.0                    # empirical SD of single-game run differential
RUN_TOTAL_SD = 4.4                   # empirical SD of total runs in a game
HOME_FIELD_ADV_RUNS = 0.18           # ~half a HR per game


def _erf_cdf(x: float, sigma: float) -> float:
    """Normal CDF P(X < x) for X ~ N(0, sigma^2). Stdlib only."""
    if sigma <= 0:
        return 0.5
    return 0.5 * (1 + math.erf(x / (sigma * math.sqrt(2))))


def _safe(v, default: float) -> float:
    if v is None:
        return default
    try:
        f = float(v)
        if math.isnan(f) or math.isinf(f):
            return default
        return f
    except (TypeError, ValueError):
        return default


def _wrc_factor(team_wrc_plus) -> float:
    """wRC+ scales linearly: 100 = league average, 110 = 10% better, etc."""
    v = _safe(team_wrc_plus, 100.0)
    # damp extreme values
    return max(0.70, min(1.30, v / 100.0))


def _pitcher_factor(xera, era, ip) -> float:
    """Lower xERA/ERA → fewer runs allowed → multiplier < 1.0.

    Regress small samples (IP < 30) toward league average using a weight that
    grows with IP. This prevents an 18-IP April outlier from dominating.
    """
    pitcher_era = _safe(xera, _safe(era, LEAGUE_AVG_ERA))
    ip_v = _safe(ip, 0.0)
    weight = min(1.0, ip_v / 90.0)
    effective = pitcher_era * weight + LEAGUE_AVG_ERA * (1.0 - weight)
    factor = effective / LEAGUE_AVG_ERA
    return max(0.55, min(1.55, factor))


def _bullpen_factor(team_era) -> float:
    """Used as a small nudge — bullpens typically pitch the last 3-4 innings."""
    bp = _safe(team_era, LEAGUE_AVG_ERA)
    return max(0.85, min(1.15, bp / LEAGUE_AVG_ERA))


def _temp_factor(temp_f) -> float:
    """+1.5% per 10°F above 70, -1.5% per 10°F below. Indoor games are neutral."""
    if temp_f is None:
        return 1.0
    delta = _safe(temp_f, 70.0) - 70.0
    return 1.0 + (delta / 10.0) * 0.015


def _roof_factor(roof: str, temp_f) -> float:
    """If the roof is closed (dome) we ignore weather entirely."""
    if (roof or "").lower() == "dome":
        return 1.0
    return _temp_factor(temp_f)


def _ump_factor(favor_runs) -> float:
    """`favor_runs` is positive when the umpire's zone helps offense (more balls)."""
    if favor_runs is None:
        return 1.0
    v = _safe(favor_runs, 0.0)
    # cap at +/- 0.5 runs of impact
    v = max(-0.5, min(0.5, v))
    return 1.0 + v * 0.04


def _american_to_prob(odds) -> Optional[float]:
    if odds is None:
        return None
    try:
        o = float(odds)
    except (TypeError, ValueError):
        return None
    if o > 0:
        return 100.0 / (o + 100.0)
    return -o / (-o + 100.0)


def _prob_to_american(p: float) -> int:
    p = max(0.01, min(0.99, p))
    if p >= 0.5:
        return int(round(-(p / (1 - p)) * 100))
    return int(round((1 - p) / p * 100))


def predict(record: dict) -> dict:
    """Return a dict of prediction fields to merge into the game record."""
    home_id = None
    # ballparks keyed by home team_id from MLB API; we don't carry team_id on the
    # record so resolve by name.
    home_name = record.get("home_team", "")
    for tid, info in ballparks.PARKS.items():
        if info["team"] == home_name:
            home_id = tid
            break
    park = ballparks.for_team(home_id) if home_id else {}
    park_run = _safe(park.get("run_factor"), 1.0) if park else 1.0
    park_hr = _safe(park.get("hr_factor"), 1.0) if park else 1.0
    roof = (park or {}).get("roof", "")

    temp_f = record.get("temp_f")
    weather = _roof_factor(roof, temp_f)
    ump = _ump_factor(record.get("ump_favor_runs"))

    # Per-side factors
    home_wrc_f = _wrc_factor(record.get("home_team_wrc_plus"))
    away_wrc_f = _wrc_factor(record.get("away_team_wrc_plus"))
    home_pitch_f = _pitcher_factor(
        record.get("home_pitcher_xera"),
        record.get("home_pitcher_era"),
        record.get("home_pitcher_ip"),
    )
    away_pitch_f = _pitcher_factor(
        record.get("away_pitcher_xera"),
        record.get("away_pitcher_era"),
        record.get("away_pitcher_ip"),
    )
    home_bullpen_f = _bullpen_factor(record.get("home_team_era"))
    away_bullpen_f = _bullpen_factor(record.get("away_team_era"))

    # Combined pitching factor: weight starter 70%, bullpen 30%
    home_total_pitching = home_pitch_f * 0.70 + home_bullpen_f * 0.30
    away_total_pitching = away_pitch_f * 0.70 + away_bullpen_f * 0.30

    expected_home = (
        LEAGUE_AVG_RUNS
        * home_wrc_f
        * away_total_pitching
        * park_run
        * weather
        * ump
        + HOME_FIELD_ADV_RUNS / 2
    )
    expected_away = (
        LEAGUE_AVG_RUNS
        * away_wrc_f
        * home_total_pitching
        * park_run
        * weather
        * ump
        - HOME_FIELD_ADV_RUNS / 2
    )
    # Floor at 0.5 (you can't really score negative runs)
    expected_home = max(0.5, expected_home)
    expected_away = max(0.5, expected_away)

    total = expected_home + expected_away
    margin = expected_home - expected_away  # positive = home favored

    home_win_pct = _erf_cdf(margin, RUN_DIFF_SD)
    away_win_pct = 1.0 - home_win_pct

    vegas_total = record.get("total")
    over_pct = None
    under_pct = None
    if vegas_total is not None:
        # P(total > line) under normal centered on `total` (our pred) w/ sigma RUN_TOTAL_SD
        z = (vegas_total - total) / RUN_TOTAL_SD
        over_pct = 1.0 - _erf_cdf(z, 1.0)
        under_pct = 1.0 - over_pct

    cover_home_pct = _erf_cdf(margin - 1.5, RUN_DIFF_SD)
    cover_away_pct = 1.0 - _erf_cdf(margin + 1.5, RUN_DIFF_SD)

    # Edges (our prob - vegas implied prob)
    vegas_home_p = _american_to_prob(record.get("moneyline_home"))
    vegas_away_p = _american_to_prob(record.get("moneyline_away"))
    edge_ml_home = (home_win_pct - vegas_home_p) if vegas_home_p is not None else None
    edge_ml_away = (away_win_pct - vegas_away_p) if vegas_away_p is not None else None

    vegas_over_p = _american_to_prob(record.get("total_over_price"))
    vegas_under_p = _american_to_prob(record.get("total_under_price"))
    edge_over = (over_pct - vegas_over_p) if (over_pct is not None and vegas_over_p is not None) else None
    edge_under = (under_pct - vegas_under_p) if (under_pct is not None and vegas_under_p is not None) else None

    vegas_rl_home_p = _american_to_prob(record.get("run_line_home_price"))
    vegas_rl_away_p = _american_to_prob(record.get("run_line_away_price"))
    edge_rl_home = (cover_home_pct - vegas_rl_home_p) if vegas_rl_home_p is not None else None
    edge_rl_away = (cover_away_pct - vegas_rl_away_p) if vegas_rl_away_p is not None else None

    factors_home = {
        "league_base": LEAGUE_AVG_RUNS,
        "home_wrc_plus": home_wrc_f,
        "away_pitching": away_total_pitching,
        "park_run": park_run,
        "weather_temp": weather,
        "umpire": ump,
        "home_field_adv_runs": HOME_FIELD_ADV_RUNS / 2,
    }
    factors_away = {
        "league_base": LEAGUE_AVG_RUNS,
        "away_wrc_plus": away_wrc_f,
        "home_pitching": home_total_pitching,
        "park_run": park_run,
        "weather_temp": weather,
        "umpire": ump,
        "home_field_adv_runs": -HOME_FIELD_ADV_RUNS / 2,
    }

    # Recommendation: biggest positive edge ≥ 3%
    candidates = [
        ("Home ML", edge_ml_home),
        ("Away ML", edge_ml_away),
        ("Over", edge_over),
        ("Under", edge_under),
        ("Home -1.5", edge_rl_home),
        ("Away +1.5", edge_rl_away),
    ]
    best = max(
        ((label, edge) for label, edge in candidates if edge is not None),
        key=lambda x: x[1],
        default=(None, None),
    )
    recommendation = "—"
    if best[1] is not None and best[1] >= 0.03:
        recommendation = f"{best[0]} (+{best[1] * 100:.1f}% edge)"

    return {
        "pred_runs_home": round(expected_home, 2),
        "pred_runs_away": round(expected_away, 2),
        "pred_total": round(total, 2),
        "pred_margin": round(margin, 2),
        "pred_home_win_pct": round(home_win_pct, 4),
        "pred_away_win_pct": round(away_win_pct, 4),
        "pred_over_pct": round(over_pct, 4) if over_pct is not None else None,
        "pred_under_pct": round(under_pct, 4) if under_pct is not None else None,
        "pred_cover_home_pct": round(cover_home_pct, 4),
        "pred_cover_away_pct": round(cover_away_pct, 4),
        "pred_implied_ml_home": _prob_to_american(home_win_pct),
        "pred_implied_ml_away": _prob_to_american(away_win_pct),
        "edge_ml_home_pct": round(edge_ml_home, 4) if edge_ml_home is not None else None,
        "edge_ml_away_pct": round(edge_ml_away, 4) if edge_ml_away is not None else None,
        "edge_total_over_pct": round(edge_over, 4) if edge_over is not None else None,
        "edge_total_under_pct": round(edge_under, 4) if edge_under is not None else None,
        "edge_run_line_home_pct": round(edge_rl_home, 4) if edge_rl_home is not None else None,
        "edge_run_line_away_pct": round(edge_rl_away, 4) if edge_rl_away is not None else None,
        "pred_factors_home": factors_home,
        "pred_factors_away": factors_away,
        "pred_park_hr_factor": park_hr,
        "pred_recommendation": recommendation,
    }


PREDICTION_FIELDS = [
    "pred_runs_home", "pred_runs_away", "pred_total", "pred_margin",
    "pred_home_win_pct", "pred_away_win_pct",
    "pred_over_pct", "pred_under_pct",
    "pred_cover_home_pct", "pred_cover_away_pct",
    "pred_implied_ml_home", "pred_implied_ml_away",
    "edge_ml_home_pct", "edge_ml_away_pct",
    "edge_total_over_pct", "edge_total_under_pct",
    "edge_run_line_home_pct", "edge_run_line_away_pct",
    "pred_park_hr_factor", "pred_recommendation",
]
