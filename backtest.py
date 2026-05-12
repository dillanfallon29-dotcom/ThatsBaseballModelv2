"""
Backtest the prediction model against historical MLB games.

Pulls completed games from MLB StatsAPI over a configurable date range, rebuilds
the slate inputs from current-season stats (with a known look-ahead caveat),
runs the model, and reports prediction accuracy.

Usage:
  python backtest.py                    # last 7 days
  python backtest.py --days 30          # last 30 days
  python backtest.py --start 2026-04-01 --end 2026-05-01

LIMITATIONS:
- We use CURRENT season stats (xERA, wRC+, etc.) to predict PAST games. This
  injects look-ahead bias: stats accrued AFTER a game are visible in our inputs
  for that game. Treat results as a SANITY CHECK, not a true out-of-sample test.
- Opening lines aren't available historically on the free Odds API tier, so
  the betting-edge analysis below is omitted; we only report runs/win-prob
  accuracy.
- Pitcher splits (vs L/R, last-5) and BvP are also "current-season totals"
  which contain post-game data.
"""

from __future__ import annotations

import argparse
import statistics
from datetime import date, timedelta
from typing import Optional

import requests

import model as predictor
from sources import mlb_statsapi as mlb
from sources import savant
from sources import fangraphs as fg
from slate import _build_game_record, SlateOptions
from concurrent.futures import ThreadPoolExecutor


def fetch_completed_games(start: date, end: date) -> list[dict]:
    """Return final games between start and end inclusive."""
    resp = requests.get(
        "https://statsapi.mlb.com/api/v1/schedule",
        params={
            "sportId": 1,
            "startDate": start.isoformat(),
            "endDate": end.isoformat(),
            "hydrate": "probablePitcher,team,venue,linescore,decisions",
        },
        timeout=30,
        headers={"User-Agent": "Mozilla/5.0 (backtest.py)"},
    )
    resp.raise_for_status()
    games: list[dict] = []
    for d in resp.json().get("dates", []):
        for g in d.get("games", []):
            if (g.get("status") or {}).get("abstractGameState") == "Final":
                games.append(g)
    return games


def parse_actual(game: dict) -> Optional[dict]:
    linescore = game.get("linescore") or {}
    teams = linescore.get("teams") or {}
    home = (teams.get("home") or {}).get("runs")
    away = (teams.get("away") or {}).get("runs")
    if home is None or away is None:
        return None
    return {
        "actual_home_runs": int(home),
        "actual_away_runs": int(away),
        "actual_total": int(home) + int(away),
        "actual_margin": int(home) - int(away),
        "actual_home_won": home > away,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--start", type=str, default=None)
    ap.add_argument("--end", type=str, default=None)
    ap.add_argument("--max-games", type=int, default=200, help="cap on games to process")
    ap.add_argument("--enable-bvp", action="store_true", help="pull BvP (slow)")
    args = ap.parse_args()

    if args.start and args.end:
        start = date.fromisoformat(args.start)
        end = date.fromisoformat(args.end)
    else:
        end = mlb.eastern_today() - timedelta(days=1)
        start = end - timedelta(days=args.days - 1)
    print(f"Backtesting {start} to {end} ({(end - start).days + 1} days)...")

    games = fetch_completed_games(start, end)
    print(f"  found {len(games)} completed games")
    games = games[: args.max_games]

    season = start.year
    print("  loading leaderboards (FanGraphs + Savant)...")
    fg_pitching = fg.pitching_leaderboard(season) if fg.available() else None
    fg_team_pitching = fg.team_pitching(season) if fg.available() else None
    fg_team_batting = fg.team_batting(season) if fg.available() else None
    try: savant_xstats = savant.expected_stats_pitchers(season)
    except Exception: savant_xstats = None
    try: savant_arsenal = savant.pitch_arsenal_pitchers(season)
    except Exception: savant_arsenal = None
    try: savant_batter_arsenal = savant.pitch_arsenal_batters(season)
    except Exception: savant_batter_arsenal = None

    standings = mlb.fetch_standings(season) or {}

    opts = SlateOptions(
        target=end,
        enable_savant=True,
        enable_fangraphs=True,
        enable_odds=False,          # skip live odds for historical
        enable_weather=False,        # skip weather for historical
        enable_rotowire=False,
        enable_umpscorecards=False,
        enable_statmuse_xcheck=False,
        enable_batters=False,        # speed: skip batter enrichment
        enable_bvp=args.enable_bvp,
    )

    executor = ThreadPoolExecutor(max_workers=12)
    rows: list[dict] = []
    log: list[str] = []
    try:
        for i, game in enumerate(games, 1):
            actual = parse_actual(game)
            if not actual:
                continue
            try:
                rec = _build_game_record(
                    game, season, opts,
                    savant_xstats=savant_xstats,
                    savant_arsenal=savant_arsenal,
                    savant_batter_arsenal=savant_batter_arsenal,
                    fg_pitching=fg_pitching,
                    fg_team_pitching=fg_team_pitching,
                    fg_team_batting=fg_team_batting,
                    standings=standings,
                    odds_list=[],
                    opening_list=[],
                    rw_lineups={},
                    ump_assignments={},
                    log=log,
                    executor=executor,
                )
            except Exception as exc:
                log.append(f"build_failed | {game.get('gamePk')} | {exc}")
                continue
            rows.append({
                "date": (game.get("gameDate") or "")[:10],
                "matchup": f"{rec.get('away_team')} @ {rec.get('home_team')}",
                "pred_home": rec.get("pred_runs_home"),
                "pred_away": rec.get("pred_runs_away"),
                "pred_total": rec.get("pred_total"),
                "pred_margin": rec.get("pred_margin"),
                "pred_home_win_pct": rec.get("pred_home_win_pct"),
                **actual,
            })
            if i % 10 == 0:
                print(f"  processed {i}/{len(games)}...")
    finally:
        executor.shutdown(wait=True)

    if not rows:
        print("No usable games. Try a wider date range.")
        return 0

    # Metrics
    total_errors = [r["pred_total"] - r["actual_total"]
                    for r in rows if r["pred_total"] is not None]
    margin_errors = [r["pred_margin"] - r["actual_margin"]
                     for r in rows if r["pred_margin"] is not None]
    win_correct = sum(
        1 for r in rows
        if r["pred_home_win_pct"] is not None
        and (r["pred_home_win_pct"] >= 0.5) == r["actual_home_won"]
    )
    win_total = sum(1 for r in rows if r["pred_home_win_pct"] is not None)

    def _abs_mean(xs): return sum(abs(x) for x in xs) / len(xs) if xs else 0.0
    def _rms(xs): return (sum(x * x for x in xs) / len(xs)) ** 0.5 if xs else 0.0

    print()
    print(f"GAMES SCORED: {len(rows)}")
    print(f"TOTAL RUNS:   MAE {_abs_mean(total_errors):.2f}   RMSE {_rms(total_errors):.2f}")
    print(f"MARGIN:       MAE {_abs_mean(margin_errors):.2f}   RMSE {_rms(margin_errors):.2f}")
    print(f"WIN PRED:     {win_correct}/{win_total}  ({(win_correct/win_total*100 if win_total else 0):.1f}%)")

    # Write CSV
    out = f"backtest_{start.isoformat()}_to_{end.isoformat()}.csv"
    import csv
    with open(out, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        for r in rows:
            w.writerow(r)
    print(f"Per-game results written to {out}")
    print()
    print("NOTE: This backtest uses CURRENT season stats to predict PAST games,")
    print("which contains look-ahead bias. Use the results as a sanity check on")
    print("the model's general directionality, not as a true out-of-sample test.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
