"""
Slate orchestrator — pulls from every data source and produces a list of
enriched per-game records plus a log of any source/cross-check issues.

Each record is a flat dict (game-level scalar columns) with nested keys
`away_batters` / `home_batters` carrying per-batter dicts. The CSV writer only
serializes scalar columns; the JSON writer includes the nested batter data.
"""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from typing import Any, Callable, Optional

from dotenv import load_dotenv

import ballparks
import model as predictor
import props as props_engine
from sources import mlb_statsapi as mlb
from sources import savant
from sources import fangraphs as fg
from sources import statmuse
from sources import odds as odds_api
from sources import opening_odds
from sources import weather as wx
from sources import rotowire
from sources import ump as ump_src


load_dotenv()


# Column groups — used by the CSV writer and the UI to lay out output.
PITCHER_FIELDS = [
    "name", "age", "hand", "record",
    "era", "xfip", "siera", "xera",
    "whip", "k_per_9", "bb_per_9", "k_bb", "hr_per_9",
    "babip", "lob_pct", "gb_pct", "hard_pct", "barrel_pct",
    "xwoba_against", "xba_against", "xslg_against",
    "war", "ip",
    "arsenal_summary",
    "vs_l_ops", "vs_r_ops", "home_era", "away_era",
    "last5_era", "last5_whip",
]
GAME_FIELDS = [
    "home_team", "away_team", "game_pk", "first_pitch_et", "venue",
]
TEAM_FIELDS = [
    "record", "l10", "run_diff",
    "era", "whip", "wrc_plus", "woba", "ops",
]
BETTING_FIELDS = [
    "moneyline_home", "moneyline_away",
    "run_line_home_pts", "run_line_home_price",
    "run_line_away_pts", "run_line_away_price",
    "total", "total_over_price", "total_under_price",
    "book_count",
    "open_moneyline_home", "open_moneyline_away",
    "open_run_line_home_pts", "open_run_line_home_price",
    "open_run_line_away_pts", "open_run_line_away_price",
    "open_total", "open_total_over_price", "open_total_under_price",
]
WEATHER_FIELDS = [
    "temp_f", "feels_like_f", "wind_speed_mph", "wind_dir_cardinal",
    "wind_gust_mph", "humidity_pct", "clouds_pct", "condition",
    "description", "pop", "roof",
]
UMPIRE_FIELDS = [
    "hp_umpire", "ump_accuracy_pct", "ump_consistency_pct", "ump_favor_runs",
]
LINEUP_FIELDS = [
    "lineup_status", "away_lineup", "home_lineup",
]


def all_columns() -> list[str]:
    cols = list(GAME_FIELDS)
    for side in ("away", "home"):
        cols += [f"{side}_pitcher_{f}" for f in PITCHER_FIELDS]
    for side in ("away", "home"):
        cols += [f"{side}_team_{f}" for f in TEAM_FIELDS]
    cols += BETTING_FIELDS
    cols += WEATHER_FIELDS
    cols += UMPIRE_FIELDS
    cols += LINEUP_FIELDS
    cols += predictor.PREDICTION_FIELDS
    return cols


# ----------------------- main orchestrator -----------------------


@dataclass
class SlateOptions:
    target: date
    enable_savant: bool = True
    enable_fangraphs: bool = True
    enable_odds: bool = True
    enable_weather: bool = True
    enable_rotowire: bool = True
    enable_umpscorecards: bool = True
    enable_statmuse_xcheck: bool = True
    enable_batters: bool = True
    enable_bvp: bool = True


def build_slate(opts: SlateOptions,
                progress: Optional[Callable[[str], None]] = None
                ) -> tuple[list[dict], list[str], dict]:
    """Returns (records, log_lines, slate_meta). slate_meta holds slate-wide
    cross-game artifacts like the home-run parlay of the day."""
    log: list[str] = []
    say = progress or (lambda _msg: None)

    say("Fetching MLB schedule...")
    games = mlb.fetch_schedule(opts.target)
    if not games:
        return [], log, {}

    season = opts.target.year

    # Pre-pull league-wide DataFrames once (used as lookup tables).
    savant_xstats = None
    savant_arsenal = None
    fg_pitching = None
    fg_team_pitching = None
    fg_team_batting = None

    say("Fetching Baseball Savant leaderboards...")
    savant_batter_arsenal = None
    if opts.enable_savant:
        try:
            savant_xstats = savant.expected_stats_pitchers(season)
        except Exception as exc:
            log.append(f"savant_expected_stats | fetch_failed | {exc}")
        try:
            savant_arsenal = savant.pitch_arsenal_pitchers(season)
        except Exception as exc:
            log.append(f"savant_pitch_arsenal | fetch_failed | {exc}")
        try:
            savant_batter_arsenal = savant.pitch_arsenal_batters(season)
        except Exception as exc:
            log.append(f"savant_batter_arsenal | fetch_failed | {exc}")

    say("Fetching FanGraphs leaderboards (slow on first run)...")
    if opts.enable_fangraphs:
        if not fg.available():
            log.append("fangraphs | unavailable | pybaseball not installed correctly")
        else:
            fg_pitching = fg.pitching_leaderboard(season)
            if fg_pitching is None or fg_pitching.empty:
                log.append("fangraphs_pitching | empty_result | season may not have started")
            fg_team_pitching = fg.team_pitching(season)
            fg_team_batting = fg.team_batting(season)

    say("Fetching standings...")
    standings = mlb.fetch_standings(season) or {}

    say("Fetching betting odds...")
    odds_list: list = []
    opening_list: list = []
    if opts.enable_odds and os.environ.get("ODDS_API_KEY"):
        try:
            odds_list = odds_api.fetch_mlb_odds()
        except odds_api.OddsError as exc:
            log.append(f"odds | {exc}")
        except Exception as exc:
            log.append(f"odds | fetch_failed | {exc}")

        # Capture today's first snapshot as the "opening" odds; reuse on later refreshes.
        if odds_list:
            opening_odds.save_if_missing(opts.target, odds_list)
        opening_list = opening_odds.load(opts.target) or odds_list
    elif opts.enable_odds:
        log.append("odds | skipped | ODDS_API_KEY not set in .env")

    say("Fetching RotoWire lineups...")
    rw_lineups: dict = {}
    if opts.enable_rotowire:
        try:
            rw_lineups = rotowire.fetch_lineups(opts.target)
        except Exception as exc:
            log.append(f"rotowire | fetch_failed | {exc}")

    say("Fetching umpire data...")
    ump_assignments: dict = {}
    if opts.enable_umpscorecards:
        try:
            ump_assignments = ump_src.fetch_assignments(opts.target)
        except Exception as exc:
            log.append(f"umpscorecards | fetch_failed | {exc}")

    # Shared thread pool for batter enrichment across all games
    executor = ThreadPoolExecutor(max_workers=16, thread_name_prefix="enrich")

    say(f"Enriching {len(games)} game(s)...")
    records: list[dict] = []
    try:
        for i, game in enumerate(games, 1):
            record = _build_game_record(
                game, season, opts,
                savant_xstats=savant_xstats,
                savant_arsenal=savant_arsenal,
                savant_batter_arsenal=savant_batter_arsenal,
                fg_pitching=fg_pitching,
                fg_team_pitching=fg_team_pitching,
                fg_team_batting=fg_team_batting,
                standings=standings,
                odds_list=odds_list,
                opening_list=opening_list,
                rw_lineups=rw_lineups,
                ump_assignments=ump_assignments,
                log=log,
                executor=executor,
            )
            records.append(record)
            say(f"  game {i}/{len(games)}: {record.get('away_team')} @ {record.get('home_team')}")
    finally:
        executor.shutdown(wait=True)

    # Slate-wide artifacts
    slate_meta: dict = {}
    try:
        slate_meta["home_run_parlay"] = props_engine.build_home_run_parlay(records)
    except Exception as exc:
        log.append(f"home_run_parlay | build_failed | {exc}")
        slate_meta["home_run_parlay"] = {}
    try:
        slate_meta["jp_mulligan"] = props_engine.build_jp_mulligan_slate(records)
    except Exception as exc:
        log.append(f"jp_mulligan_slate | build_failed | {exc}")
        slate_meta["jp_mulligan"] = {"parlays": []}
    try:
        slate_meta["lock_picks"] = props_engine.generate_lock_picks(
            records, target_date_iso=opts.target.isoformat(), max_picks=3
        )
    except Exception as exc:
        log.append(f"lock_picks | build_failed | {exc}")
        slate_meta["lock_picks"] = []

    return records, log, slate_meta


def _build_game_record(game, season, opts: SlateOptions, *,
                       savant_xstats, savant_arsenal, savant_batter_arsenal,
                       fg_pitching, fg_team_pitching, fg_team_batting,
                       standings, odds_list, opening_list, rw_lineups, ump_assignments,
                       log: list[str], executor: ThreadPoolExecutor) -> dict:
    teams = game.get("teams", {})
    home_block = teams.get("home", {})
    away_block = teams.get("away", {})
    home_team_obj = home_block.get("team", {})
    away_team_obj = away_block.get("team", {})
    home_name = home_team_obj.get("name", "")
    away_name = away_team_obj.get("name", "")
    home_id = home_team_obj.get("id")
    away_id = away_team_obj.get("id")
    venue = (game.get("venue") or {}).get("name") or (ballparks.for_team(home_id) or {}).get("park", "")

    record: dict[str, Any] = {c: None for c in all_columns()}
    record["home_team"] = home_name
    record["away_team"] = away_name
    record["game_pk"] = game.get("gamePk")
    record["first_pitch_et"] = mlb.format_game_time(game.get("gameDate"))
    record["venue"] = venue
    record["away_batters"] = []
    record["home_batters"] = []

    # Pitchers
    away_pitcher_id = None
    home_pitcher_id = None
    away_pitcher_hand = None
    home_pitcher_hand = None
    for side, side_block in (("away", away_block), ("home", home_block)):
        pp = side_block.get("probablePitcher")
        if not pp or not pp.get("id"):
            record[f"{side}_pitcher_name"] = "TBD"
            continue
        _fill_pitcher(record, side, pp, season, opts, savant_xstats, savant_arsenal,
                       fg_pitching, log)
        if side == "away":
            away_pitcher_id = pp.get("id")
            away_pitcher_hand = record.get("away_pitcher_hand")
        else:
            home_pitcher_id = pp.get("id")
            home_pitcher_hand = record.get("home_pitcher_hand")

    # Team rollup
    for side, team_obj in (("away", away_team_obj), ("home", home_team_obj)):
        tid = team_obj.get("id")
        if tid in standings:
            s = standings[tid]
            record[f"{side}_team_record"] = f"{s.get('wins')}-{s.get('losses')}" if s.get("wins") is not None else None
            record[f"{side}_team_l10"] = s.get("l10")
            record[f"{side}_team_run_diff"] = s.get("run_diff")
        if fg_team_pitching is not None and not fg_team_pitching.empty:
            tp = fg.lookup_team(fg_team_pitching, team_obj.get("name", ""))
            record[f"{side}_team_era"] = _round(tp.get("era"), 2)
            record[f"{side}_team_whip"] = _round(tp.get("whip"), 2)
        if fg_team_batting is not None and not fg_team_batting.empty:
            tb = fg.lookup_team(fg_team_batting, team_obj.get("name", ""))
            record[f"{side}_team_wrc_plus"] = _round(tb.get("wrc_plus"), 0)
            record[f"{side}_team_woba"] = _round(tb.get("woba"), 3)
            record[f"{side}_team_ops"] = _round(tb.get("ops"), 3)

    # Live odds
    if odds_list:
        summary = odds_api.summarize_for_game(odds_list, home_name, away_name)
        for k, v in summary.items():
            if k in record:
                record[k] = v

    # Opening odds (different keys: open_*)
    if opening_list:
        opening_summary = odds_api.summarize_for_game(opening_list, home_name, away_name)
        for k, v in opening_summary.items():
            if k == "book_count":
                continue
            okey = f"open_{k}"
            if okey in record:
                record[okey] = v

    # Weather
    park_info = ballparks.for_team(home_id) or {}
    record["roof"] = park_info.get("roof", "") if park_info else ""
    if opts.enable_weather and os.environ.get("OPENWEATHER_API_KEY") and park_info:
        try:
            forecast = wx.fetch_forecast(
                park_info["lat"], park_info["lon"],
                mlb.game_datetime_et(game.get("gameDate")),
            )
            for k in WEATHER_FIELDS:
                if k == "roof":
                    continue
                if k in forecast:
                    record[k] = forecast[k]
        except wx.WeatherError as exc:
            log.append(f"weather | {home_name} | {exc}")
        except Exception as exc:
            log.append(f"weather | {home_name} | fetch_failed | {exc}")
    elif opts.enable_weather and not os.environ.get("OPENWEATHER_API_KEY"):
        log.append("weather | skipped | OPENWEATHER_API_KEY not set in .env")

    # Lineups — confirmed first, then RotoWire projected, then previous game
    confirmed = mlb.fetch_boxscore_lineups(game.get("gamePk")) if game.get("gamePk") else {"home": [], "away": []}
    rw_record = _match_rotowire(rw_lineups, home_name, away_name)

    confirmed_away = confirmed.get("away") or []
    confirmed_home = confirmed.get("home") or []
    rw_away = _coerce_lineup(rw_record.get("away_lineup")) if rw_record else []
    rw_home = _coerce_lineup(rw_record.get("home_lineup")) if rw_record else []

    if confirmed_away and confirmed_home:
        away_lineup, home_lineup = confirmed_away, confirmed_home
        record["lineup_status"] = "Confirmed"
    elif rw_away and rw_home:
        away_lineup, home_lineup = rw_away, rw_home
        record["lineup_status"] = "Projected (RotoWire)"
    else:
        away_lineup = confirmed_away or rw_away
        home_lineup = confirmed_home or rw_home
        if not away_lineup and away_id:
            away_lineup = mlb.fetch_last_game_lineup(away_id, opts.target)
        if not home_lineup and home_id:
            home_lineup = mlb.fetch_last_game_lineup(home_id, opts.target)
        if away_lineup or home_lineup:
            record["lineup_status"] = "Previous game"
        else:
            record["lineup_status"] = "Pending"

    record["away_lineup"] = ", ".join(_name(b) for b in away_lineup)
    record["home_lineup"] = ", ".join(_name(b) for b in home_lineup)

    # Enrich batters
    if opts.enable_batters:
        away_enriched_futures = [
            executor.submit(
                _enrich_one_batter, b, home_pitcher_id, season, opts.enable_bvp
            ) for b in away_lineup
        ]
        home_enriched_futures = [
            executor.submit(
                _enrich_one_batter, b, away_pitcher_id, season, opts.enable_bvp
            ) for b in home_lineup
        ]
        record["away_batters"] = [f.result() for f in away_enriched_futures]
        record["home_batters"] = [f.result() for f in home_enriched_futures]
    else:
        record["away_batters"] = [_minimal_batter(b) for b in away_lineup]
        record["home_batters"] = [_minimal_batter(b) for b in home_lineup]

    # Arsenal-matchup AVG: each batter's weighted AVG against the opposing
    # starter's actual pitch mix.
    if savant_batter_arsenal is not None and not savant_batter_arsenal.empty:
        home_pitcher_arsenal = record.get("home_pitcher_arsenal") or []
        away_pitcher_arsenal = record.get("away_pitcher_arsenal") or []
        for b in record["away_batters"]:
            bps = savant.lookup_batter_pitch_stats(savant_batter_arsenal, b.get("id"))
            mu = savant.matchup_avg_vs_arsenal(bps, home_pitcher_arsenal)
            b["vs_arsenal_ba"] = mu.get("ba")
            b["vs_arsenal_slg"] = mu.get("slg")
            b["vs_arsenal_coverage_pct"] = mu.get("pitches_covered_pct")
        for b in record["home_batters"]:
            bps = savant.lookup_batter_pitch_stats(savant_batter_arsenal, b.get("id"))
            mu = savant.matchup_avg_vs_arsenal(bps, away_pitcher_arsenal)
            b["vs_arsenal_ba"] = mu.get("ba")
            b["vs_arsenal_slg"] = mu.get("slg")
            b["vs_arsenal_coverage_pct"] = mu.get("pitches_covered_pct")

    # Umpire
    ump_match = _match_rotowire(ump_assignments, home_name, away_name) or {}
    ump_name = ump_match.get("umpire_name") or (rw_record.get("umpire") if rw_record else "")
    if ump_name:
        record["hp_umpire"] = ump_name
        record["ump_accuracy_pct"] = ump_match.get("accuracy_pct")
        record["ump_consistency_pct"] = ump_match.get("consistency_pct")
        record["ump_favor_runs"] = ump_match.get("favor_runs")
        if record["ump_accuracy_pct"] is None and opts.enable_umpscorecards:
            try:
                season_stats = ump_src.fetch_umpire_season(ump_name)
                record["ump_accuracy_pct"] = season_stats.get("accuracy_pct")
                record["ump_consistency_pct"] = season_stats.get("consistency_pct")
                record["ump_favor_runs"] = season_stats.get("favor_runs")
            except Exception as exc:
                log.append(f"ump_season | {ump_name} | {exc}")

    # Predictions — runs at the end so every input is populated
    try:
        prediction = predictor.predict(record)
        record.update(prediction)
    except Exception as exc:
        log.append(f"model | {away_name}@{home_name} | predict_failed | {exc}")

    # Lock-pick props + Jamie's analyst-style parlay (JP Mulligan now slate-level)
    try:
        picks = props_engine.generate_props(record)
        record["prop_picks"] = picks
        record["jamies_play"] = props_engine.build_jamies_play(record)
    except Exception as exc:
        record["prop_picks"] = []
        record["jamies_play"] = {}
        log.append(f"props | {away_name}@{home_name} | gen_failed | {exc}")

    return record


def _fill_pitcher(record: dict, side: str, pp: dict, season: int, opts: SlateOptions,
                   savant_xstats, savant_arsenal, fg_pitching, log: list[str]) -> None:
    pitcher_id = pp.get("id")
    full_name = pp.get("fullName", "")

    try:
        base = mlb.fetch_person_season(pitcher_id, season, full_name=full_name)
    except Exception as exc:
        log.append(f"{full_name} | mlb_person | {exc}")
        base = mlb.PitcherStats(name=full_name, pitcher_id=pitcher_id)

    record[f"{side}_pitcher_id"] = pitcher_id
    record[f"{side}_pitcher_name"] = base.name or full_name or "TBD"
    record[f"{side}_pitcher_age"] = base.age
    record[f"{side}_pitcher_hand"] = base.hand
    record[f"{side}_pitcher_record"] = base.record
    record[f"{side}_pitcher_era"] = _round(base.era, 2)
    record[f"{side}_pitcher_whip"] = _round(base.whip, 2)
    record[f"{side}_pitcher_k_bb"] = _round(_normalize_kbb(base.k_bb), 2)
    record[f"{side}_pitcher_hr_per_9"] = _round(_per9(base.home_runs_allowed, base.innings), 2)
    record[f"{side}_pitcher_k_per_9"] = _round(_per9(base.k, base.innings), 2)
    record[f"{side}_pitcher_bb_per_9"] = _round(_per9(base.bb, base.innings), 2)
    record[f"{side}_pitcher_ip"] = _round(base.innings, 1)

    if fg_pitching is not None and not fg_pitching.empty:
        fg_data = fg.lookup_pitcher(fg_pitching, base.name or full_name)
        for k, v in fg_data.items():
            target_key = f"{side}_pitcher_{k}"
            if target_key in record:
                record[target_key] = _round(v, 2)

    if savant_xstats is not None and not savant_xstats.empty:
        xs = savant.lookup_expected(savant_xstats, pitcher_id)
        record[f"{side}_pitcher_xera"] = _round(xs.get("xera"), 2)
        record[f"{side}_pitcher_xwoba_against"] = _round(xs.get("xwoba"), 3)
        record[f"{side}_pitcher_xba_against"] = _round(xs.get("xba"), 3)
        record[f"{side}_pitcher_xslg_against"] = _round(xs.get("xslg"), 3)

    if savant_arsenal is not None and not savant_arsenal.empty:
        pitches = savant.lookup_arsenal(savant_arsenal, pitcher_id, top_n=None)
        record[f"{side}_pitcher_arsenal"] = pitches
        # Concise text summary for CSV
        summary_bits = []
        for p in pitches:
            t = p.get("type") or ""
            u = p.get("usage_pct")
            v = p.get("velocity")
            bits = [t]
            if u is not None: bits.append(f"{u:.0f}%")
            if v is not None: bits.append(f"{v:.1f}mph")
            summary_bits.append(" ".join(bits))
        record[f"{side}_pitcher_arsenal_summary"] = " | ".join(summary_bits) if summary_bits else None
    else:
        record[f"{side}_pitcher_arsenal"] = []
        record[f"{side}_pitcher_arsenal_summary"] = None

    splits = mlb.fetch_pitcher_splits(pitcher_id, season) or {}
    record[f"{side}_pitcher_vs_l_ops"] = _round((splits.get("vs_l") or {}).get("ops"), 3)
    record[f"{side}_pitcher_vs_r_ops"] = _round((splits.get("vs_r") or {}).get("ops"), 3)
    record[f"{side}_pitcher_home_era"] = _round((splits.get("home") or {}).get("era"), 2)
    record[f"{side}_pitcher_away_era"] = _round((splits.get("away") or {}).get("era"), 2)

    last_x = mlb.fetch_pitcher_last_x(pitcher_id, season) or {}
    record[f"{side}_pitcher_last5_era"] = _round(last_x.get("last5_era"), 2)
    record[f"{side}_pitcher_last5_whip"] = _round(last_x.get("last5_whip"), 2)

    if opts.enable_statmuse_xcheck and base.name:
        sm = statmuse.fetch_pitcher(base.name)
        statmuse.cross_validate(
            base.name, base.era, base.record, base.age, base.k_bb, sm, log,
        )


# ----------------------- batter enrichment -----------------------


def _enrich_one_batter(batter_entry: dict, opposing_pitcher_id: Optional[int],
                       season: int, enable_bvp: bool) -> dict:
    """Combine season, splits, BvP for one batter into a single dict."""
    bid = batter_entry.get("id")
    out = {
        "id": bid,
        "name": batter_entry.get("name", ""),
        "position": batter_entry.get("position", ""),
    }
    if not bid:
        return out

    try:
        season_data = mlb.fetch_batter_season(bid, season)
        out["age"] = season_data.get("age")
        out["bat_side"] = season_data.get("bat_side")
        out["avg"] = season_data.get("avg")
        out["obp"] = season_data.get("obp")
        out["slg"] = season_data.get("slg")
        out["ops"] = season_data.get("ops")
        out["hr"] = season_data.get("hr")
        out["rbi"] = season_data.get("rbi")
        out["sb"] = season_data.get("sb")
        out["pa"] = season_data.get("pa")
        out["ab"] = season_data.get("ab")
        out["hits"] = season_data.get("hits")
        out["bb"] = season_data.get("bb")
        out["k"] = season_data.get("k")
        out["babip"] = season_data.get("babip")
    except Exception:
        pass

    try:
        splits = mlb.fetch_batter_splits(bid, season)
        out["vs_l_avg"] = (splits.get("vs_l") or {}).get("avg")
        out["vs_l_ops"] = (splits.get("vs_l") or {}).get("ops")
        out["vs_l_pa"] = (splits.get("vs_l") or {}).get("pa")
        out["vs_r_avg"] = (splits.get("vs_r") or {}).get("avg")
        out["vs_r_ops"] = (splits.get("vs_r") or {}).get("ops")
        out["vs_r_pa"] = (splits.get("vs_r") or {}).get("pa")
    except Exception:
        pass

    if enable_bvp and opposing_pitcher_id:
        try:
            bvp = mlb.fetch_batter_vs_pitcher(bid, opposing_pitcher_id)
            out["bvp_ab"] = bvp.get("ab")
            out["bvp_h"] = bvp.get("h")
            out["bvp_hr"] = bvp.get("hr")
            out["bvp_bb"] = bvp.get("bb")
            out["bvp_k"] = bvp.get("k")
            out["bvp_avg"] = bvp.get("avg")
            out["bvp_ops"] = bvp.get("ops")
        except Exception:
            pass

    return out


def _minimal_batter(b: dict) -> dict:
    if isinstance(b, str):
        return {"name": b}
    return {"id": b.get("id"), "name": b.get("name", ""), "position": b.get("position", "")}


def _coerce_lineup(value) -> list[dict]:
    """RotoWire returns a list of name-strings; coerce to {id:None, name, position:''}."""
    out = []
    if not value:
        return out
    for v in value:
        if isinstance(v, dict):
            out.append(v)
        else:
            out.append({"id": None, "name": str(v), "position": ""})
    return out


def _name(batter_entry) -> str:
    if isinstance(batter_entry, str):
        return batter_entry
    return (batter_entry or {}).get("name", "")


# ----------------------- helpers -----------------------


def _round(v, n: int):
    if v is None:
        return None
    try:
        import math
        if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
            return None
        return round(float(v), n)
    except (TypeError, ValueError):
        return None


def _per9(numerator, ip):
    if numerator is None or ip is None or ip <= 0:
        return None
    return float(numerator) * 9.0 / float(ip)


def _normalize_kbb(v):
    import math
    if v is None:
        return None
    if isinstance(v, float) and math.isinf(v):
        return 99.9
    return float(v)


def _match_rotowire(d: dict, home: str, away: str) -> Optional[dict]:
    if not d:
        return None
    home_last = home.split()[-1].upper() if home else ""
    away_last = away.split()[-1].upper() if away else ""
    for key, val in d.items():
        ku = key.upper()
        if home_last and away_last and home_last in ku and away_last in ku:
            return val
    return None
