"""MLB StatsAPI client — schedule, probable pitchers, splits, lineups, standings."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Optional
from zoneinfo import ZoneInfo

import requests


EASTERN = ZoneInfo("America/New_York")
BASE = "https://statsapi.mlb.com/api/v1"
TIMEOUT = 15
UA = {"User-Agent": "Mozilla/5.0 (mlb_tonight.py)"}


@dataclass
class PitcherStats:
    name: str
    pitcher_id: Optional[int] = None
    age: Optional[int] = None
    hand: Optional[str] = None         # "L" or "R"
    era: Optional[float] = None
    whip: Optional[float] = None
    k: Optional[int] = None
    bb: Optional[int] = None
    wins: Optional[int] = None
    losses: Optional[int] = None
    innings: Optional[float] = None
    home_runs_allowed: Optional[int] = None

    @property
    def k_bb(self) -> Optional[float]:
        if self.k is None or self.bb is None:
            return None
        if self.bb == 0:
            return float("inf") if self.k > 0 else 0.0
        return self.k / self.bb

    @property
    def record(self) -> Optional[str]:
        if self.wins is None or self.losses is None:
            return None
        return f"{self.wins}-{self.losses}"


def eastern_today() -> date:
    return datetime.now(EASTERN).date()


def _safe_int(v) -> Optional[int]:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _safe_float(v) -> Optional[float]:
    if v in (None, "", "-.--", "--", "*.**", "INF"):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _get(path: str, **params) -> dict:
    resp = requests.get(f"{BASE}{path}", params=params, timeout=TIMEOUT, headers=UA)
    resp.raise_for_status()
    return resp.json()


def fetch_schedule(target: date) -> list[dict]:
    payload = _get(
        "/schedule",
        sportId=1,
        date=target.isoformat(),
        hydrate="probablePitcher,team,venue,linescore",
    )
    games: list[dict] = []
    for d in payload.get("dates", []):
        games.extend(d.get("games", []))
    return games


def fetch_person_season(pitcher_id: int, season: int, full_name: str = "") -> PitcherStats:
    payload = _get(
        f"/people/{pitcher_id}",
        hydrate=f"stats(group=[pitching],type=[season],season={season})",
    )
    people = payload.get("people", [])
    if not people:
        return PitcherStats(name=full_name, pitcher_id=pitcher_id)
    person = people[0]
    stats = PitcherStats(
        name=person.get("fullName", full_name),
        pitcher_id=pitcher_id,
        age=_safe_int(person.get("currentAge")),
        hand=(person.get("pitchHand") or {}).get("code"),
    )
    for block in person.get("stats", []):
        for split in block.get("splits", []):
            s = split.get("stat", {})
            stats.era = _safe_float(s.get("era"))
            stats.whip = _safe_float(s.get("whip"))
            stats.k = _safe_int(s.get("strikeOuts"))
            stats.bb = _safe_int(s.get("baseOnBalls"))
            stats.wins = _safe_int(s.get("wins"))
            stats.losses = _safe_int(s.get("losses"))
            stats.innings = _safe_float(s.get("inningsPitched"))
            stats.home_runs_allowed = _safe_int(s.get("homeRuns"))
            break
        if stats.era is not None or stats.wins is not None:
            break
    return stats


def fetch_pitcher_splits(pitcher_id: int, season: int) -> dict:
    """Return vs-LHB / vs-RHB / home / away splits (limited fields)."""
    out: dict = {}
    try:
        payload = _get(
            f"/people/{pitcher_id}/stats",
            stats="statSplits",
            group="pitching",
            season=season,
            sitCodes="vl,vr,h,a",
        )
    except requests.RequestException:
        return out
    splits_by_code = {}
    for block in payload.get("stats", []):
        for split in block.get("splits", []):
            code = split.get("split", {}).get("code")
            if not code:
                continue
            s = split.get("stat", {})
            splits_by_code[code] = {
                "ops": _safe_float(s.get("ops")),
                "avg": _safe_float(s.get("avg")),
                "era": _safe_float(s.get("era")),
            }
    out["vs_l"] = splits_by_code.get("vl", {})
    out["vs_r"] = splits_by_code.get("vr", {})
    out["home"] = splits_by_code.get("h", {})
    out["away"] = splits_by_code.get("a", {})
    return out


def fetch_pitcher_last_x(pitcher_id: int, season: int) -> dict:
    out: dict = {}
    try:
        payload = _get(
            f"/people/{pitcher_id}/stats",
            stats="lastXGames",
            group="pitching",
            season=season,
            limit=5,
        )
    except requests.RequestException:
        return out
    for block in payload.get("stats", []):
        for split in block.get("splits", []):
            s = split.get("stat", {})
            out["last5_era"] = _safe_float(s.get("era"))
            out["last5_whip"] = _safe_float(s.get("whip"))
            out["last5_k"] = _safe_int(s.get("strikeOuts"))
            out["last5_bb"] = _safe_int(s.get("baseOnBalls"))
            return out
    return out


def fetch_boxscore_lineups(game_pk: int) -> dict:
    """Return {'home': [{id, name, position}], 'away': [...]} if announced."""
    try:
        payload = _get(f"/game/{game_pk}/boxscore")
    except requests.RequestException:
        return {"home": [], "away": []}
    out = {"home": [], "away": []}
    for side in ("home", "away"):
        team_block = (payload.get("teams") or {}).get(side, {})
        batting_order = team_block.get("battingOrder") or []
        players = team_block.get("players") or {}
        entries: list[dict] = []
        for pid in batting_order:
            key = f"ID{pid}"
            player = players.get(key, {})
            person = player.get("person", {})
            pos = (player.get("position") or {}).get("abbreviation", "")
            n = person.get("fullName")
            if n:
                entries.append({"id": person.get("id"), "name": n, "position": pos})
        out[side] = entries
    return out


def fetch_team_last_game(team_id: int, before: date) -> Optional[int]:
    """Return gamePk of the team's most recent completed game before `before` (ET)."""
    from datetime import timedelta
    start = (before - timedelta(days=10)).isoformat()
    end = (before - timedelta(days=1)).isoformat()
    try:
        payload = _get(
            "/schedule", sportId=1, teamId=team_id,
            startDate=start, endDate=end,
        )
    except requests.RequestException:
        return None
    games: list[dict] = []
    for d in payload.get("dates", []):
        games.extend(d.get("games", []))
    games = [g for g in games if (g.get("status") or {}).get("abstractGameState") == "Final"]
    if not games:
        return None
    games.sort(key=lambda g: g.get("gameDate", ""), reverse=True)
    return games[0].get("gamePk")


def fetch_last_game_lineup(team_id: int, before: date) -> list[dict]:
    """Return the team's last batting order (list of {id, name, position})."""
    pk = fetch_team_last_game(team_id, before)
    if not pk:
        return []
    lineups = fetch_boxscore_lineups(pk)
    # Identify which side this team was on
    try:
        payload = _get(f"/game/{pk}/boxscore")
    except requests.RequestException:
        return []
    for side in ("home", "away"):
        side_team_id = ((payload.get("teams") or {}).get(side, {}).get("team") or {}).get("id")
        if side_team_id == team_id:
            return lineups.get(side, [])
    return []


def fetch_batter_season(batter_id: int, season: int) -> dict:
    """Return season batting stats: AVG, OBP, SLG, OPS, HR, RBI, etc."""
    try:
        payload = _get(
            f"/people/{batter_id}",
            hydrate=f"stats(group=[hitting],type=[season],season={season})",
        )
    except requests.RequestException:
        return {}
    people = payload.get("people", [])
    if not people:
        return {}
    person = people[0]
    out = {
        "id": batter_id,
        "name": person.get("fullName", ""),
        "bat_side": (person.get("batSide") or {}).get("code"),
        "age": _safe_int(person.get("currentAge")),
    }
    for block in person.get("stats", []):
        for split in block.get("splits", []):
            s = split.get("stat", {})
            out["avg"] = _safe_float(s.get("avg"))
            out["obp"] = _safe_float(s.get("obp"))
            out["slg"] = _safe_float(s.get("slg"))
            out["ops"] = _safe_float(s.get("ops"))
            out["hr"] = _safe_int(s.get("homeRuns"))
            out["rbi"] = _safe_int(s.get("rbi"))
            out["sb"] = _safe_int(s.get("stolenBases"))
            out["pa"] = _safe_int(s.get("plateAppearances"))
            out["ab"] = _safe_int(s.get("atBats"))
            out["hits"] = _safe_int(s.get("hits"))
            out["doubles"] = _safe_int(s.get("doubles"))
            out["triples"] = _safe_int(s.get("triples"))
            out["bb"] = _safe_int(s.get("baseOnBalls"))
            out["k"] = _safe_int(s.get("strikeOuts"))
            out["babip"] = _safe_float(s.get("babip"))
            return out
    return out


def fetch_batter_splits(batter_id: int, season: int) -> dict:
    """Return vs-LHP / vs-RHP splits: {'vs_l': {avg,obp,slg,ops}, 'vs_r': {...}}."""
    out: dict = {}
    try:
        payload = _get(
            f"/people/{batter_id}/stats",
            stats="statSplits",
            group="hitting",
            season=season,
            sitCodes="vl,vr",
        )
    except requests.RequestException:
        return out
    by_code: dict = {}
    for block in payload.get("stats", []):
        for split in block.get("splits", []):
            code = (split.get("split") or {}).get("code")
            if not code:
                continue
            s = split.get("stat", {})
            by_code[code] = {
                "avg": _safe_float(s.get("avg")),
                "obp": _safe_float(s.get("obp")),
                "slg": _safe_float(s.get("slg")),
                "ops": _safe_float(s.get("ops")),
                "pa": _safe_int(s.get("plateAppearances")),
                "hr": _safe_int(s.get("homeRuns")),
            }
    return {"vs_l": by_code.get("vl", {}), "vs_r": by_code.get("vr", {})}


def fetch_batter_vs_pitcher(batter_id: int, pitcher_id: int) -> dict:
    """Career head-to-head: this batter vs this pitcher."""
    try:
        payload = _get(
            f"/people/{batter_id}/stats",
            stats="vsPlayer",
            opposingPlayerId=pitcher_id,
            group="hitting",
            sportId=1,
        )
    except requests.RequestException:
        return {}
    for block in payload.get("stats", []):
        for split in block.get("splits", []):
            s = split.get("stat", {})
            return {
                "ab": _safe_int(s.get("atBats")),
                "h": _safe_int(s.get("hits")),
                "hr": _safe_int(s.get("homeRuns")),
                "bb": _safe_int(s.get("baseOnBalls")),
                "k": _safe_int(s.get("strikeOuts")),
                "avg": _safe_float(s.get("avg")),
                "obp": _safe_float(s.get("obp")),
                "slg": _safe_float(s.get("slg")),
                "ops": _safe_float(s.get("ops")),
            }
    return {}


def fetch_standings(season: int) -> dict[int, dict]:
    """Return {team_id: {wins, losses, l10, run_diff, ...}} for all 30 teams."""
    try:
        payload = _get("/standings", leagueId="103,104", season=season)
    except requests.RequestException:
        return {}
    out: dict[int, dict] = {}
    for record in payload.get("records", []):
        for tr in record.get("teamRecords", []):
            team = tr.get("team", {})
            tid = team.get("id")
            if not tid:
                continue
            l10 = ""
            for split in tr.get("records", {}).get("splitRecords", []):
                if split.get("type") == "lastTen":
                    l10 = f"{split.get('wins')}-{split.get('losses')}"
                    break
            out[tid] = {
                "name": team.get("name", ""),
                "wins": tr.get("wins"),
                "losses": tr.get("losses"),
                "pct": tr.get("winningPercentage"),
                "run_diff": tr.get("runDifferential"),
                "l10": l10,
                "streak": (tr.get("streak") or {}).get("streakCode", ""),
            }
    return out


def format_game_time(iso_utc: Optional[str]) -> str:
    if not iso_utc:
        return ""
    try:
        dt = datetime.fromisoformat(iso_utc.replace("Z", "+00:00")).astimezone(EASTERN)
    except (TypeError, ValueError):
        return ""
    hour12 = dt.hour % 12 or 12
    return f"{hour12}:{dt.minute:02d} {dt.strftime('%p')}"


def game_datetime_et(iso_utc: Optional[str]) -> Optional[datetime]:
    if not iso_utc:
        return None
    try:
        return datetime.fromisoformat(iso_utc.replace("Z", "+00:00")).astimezone(EASTERN)
    except (TypeError, ValueError):
        return None
