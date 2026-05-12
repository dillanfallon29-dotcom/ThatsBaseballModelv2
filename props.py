"""
Prop-bet engine — generates high-confidence per-game prop candidates.

We don't have live prop-market odds (the Odds API free tier doesn't include
player props). Instead we compute our own model probability for common prop
markets and surface picks where the probability is high enough to be worth a
big-favorite price (-300 to -500 range, i.e. ~75-85% implied).

The user then checks their book's actual line and decides if the price is
fair given our probability. We attach a `max_fair_price_american` so it's
quick to compare.
"""

from __future__ import annotations

import math
from typing import Optional


# ----- math helpers -----

def _normal_cdf(z: float) -> float:
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def _safe_f(v, default: Optional[float] = None) -> Optional[float]:
    if v is None:
        return default
    try:
        f = float(v)
        if math.isnan(f) or math.isinf(f):
            return default
        return f
    except (TypeError, ValueError):
        return default


def _prob_to_american(p: float) -> int:
    p = max(0.005, min(0.995, p))
    if p >= 0.5:
        return int(round(-(p / (1 - p)) * 100))
    return int(round((1 - p) / p * 100))


def _hit_prob_per_ab(avg: float, vs_hand_avg: Optional[float], bvp_avg: Optional[float], bvp_ab: Optional[float]) -> float:
    """Blended P(hit) per at-bat, lightly weighted by hand splits and BvP."""
    if avg is None:
        return 0.0
    weight = 1.0
    blended = avg
    if vs_hand_avg is not None:
        blended = 0.65 * avg + 0.35 * vs_hand_avg
    if bvp_avg is not None and bvp_ab and bvp_ab >= 8:
        # Regress BvP toward blended by sample size
        bvp_weight = min(0.30, bvp_ab / 30.0)
        blended = (1 - bvp_weight) * blended + bvp_weight * bvp_avg
    # Cap to plausible range
    return max(0.10, min(0.50, blended))


# ----- prop generators -----

def _hit_props(record: dict) -> list[dict]:
    """Top-of-order hitters likely to record 1+ hit."""
    picks: list[dict] = []
    for side, opposing_side in (("away", "home"), ("home", "away")):
        batters = record.get(f"{side}_batters", []) or []
        opp_p_hand = record.get(f"{opposing_side}_pitcher_hand")
        opp_p_name = record.get(f"{opposing_side}_pitcher_name") or "TBD"
        opp_p_baa_xba = _safe_f(record.get(f"{opposing_side}_pitcher_xba_against"))
        for i, b in enumerate(batters, 1):
            if i > 5:  # focus on top of order; bottom-order has lower AB expectancy
                break
            avg = _safe_f(b.get("avg"))
            if avg is None or avg < 0.250:
                continue
            pa = _safe_f(b.get("pa"), 0)
            if pa is None or pa < 40:
                continue
            vs_hand_avg = _safe_f(
                b.get("vs_l_avg") if opp_p_hand == "L" else b.get("vs_r_avg")
            )
            bvp_avg = _safe_f(b.get("bvp_avg"))
            bvp_ab = _safe_f(b.get("bvp_ab"))
            p_hit_per_ab = _hit_prob_per_ab(avg, vs_hand_avg, bvp_avg, bvp_ab)
            # Adjust slightly down if facing strong pitcher
            if opp_p_baa_xba is not None:
                # If pitcher allows less than league .240 xBA, mild reduction
                delta = (0.240 - opp_p_baa_xba) * 0.5
                p_hit_per_ab = max(0.10, p_hit_per_ab - delta)
            # P(at least 1 hit in N ABs). Top-of-order ≈ 4 ABs.
            expected_ab = 4 if i <= 3 else 3.5
            p_at_least_one = 1 - (1 - p_hit_per_ab) ** expected_ab
            if p_at_least_one < 0.75:
                continue
            rationale_bits = [f"Hitting {avg:.3f}"]
            if vs_hand_avg is not None:
                rationale_bits.append(f"vs {opp_p_hand}HP {vs_hand_avg:.3f}")
            arsenal_ba = _safe_f(b.get("vs_arsenal_ba"))
            if arsenal_ba is not None:
                rationale_bits.append(f"vs his arsenal {arsenal_ba:.3f}")
            if bvp_ab and bvp_avg is not None and bvp_ab >= 8:
                rationale_bits.append(f"BvP {int(bvp_ab)}AB {bvp_avg:.3f}")
            rationale_bits.append(f"order #{i}, {expected_ab:.1f} expected ABs")
            picks.append({
                "type": "Hit",
                "side": side,
                "player": b.get("name", "?"),
                "player_id": b.get("id"),
                "game_pk": record.get("game_pk"),
                "description": f"{b.get('name', '?')} to record 1+ hit (vs {opp_p_name})",
                "line": None,
                "probability": p_at_least_one,
                "max_fair_price_american": _prob_to_american(p_at_least_one),
                "rationale": " · ".join(rationale_bits),
            })
    return picks


def _strikeout_props(record: dict) -> list[dict]:
    """Pitcher strikeouts Over X.5 — fade ace Ks props at low lines."""
    picks: list[dict] = []
    for side in ("away", "home"):
        name = record.get(f"{side}_pitcher_name") or "TBD"
        if name in ("TBD", None):
            continue
        k_per_9 = _safe_f(record.get(f"{side}_pitcher_k_per_9"))
        ip = _safe_f(record.get(f"{side}_pitcher_ip"))
        if k_per_9 is None or ip is None or ip < 25:
            continue
        # Expected IP for a starting pitcher today. Veterans go longer; high-K guys often pulled at 95 pitches.
        expected_ip = 5.5
        if k_per_9 >= 10.5:
            expected_ip = 5.7
        expected_ks = k_per_9 * expected_ip / 9.0
        # SD ≈ 1.5 Ks per start. Evaluate the over for line = expected_ks - 1.5 (the "safe" -300/-500 range)
        for candidate_line_offset in (-2.0, -1.5, -1.0, -0.5):
            line = max(2.5, math.floor(expected_ks * 2) / 2 + candidate_line_offset)
            if line < 2.5:
                continue
            z = (line + 0.5 - expected_ks) / 1.5
            prob_over = 1 - _normal_cdf(z)
            if prob_over >= 0.82:
                picks.append({
                    "type": "Strikeouts",
                    "side": side,
                    "player": name,
                    "player_id": record.get(f"{side}_pitcher_id"),
                    "game_pk": record.get("game_pk"),
                    "description": f"{name} Over {line} Ks",
                    "line": line,
                    "probability": prob_over,
                    "max_fair_price_american": _prob_to_american(prob_over),
                    "rationale": (
                        f"K/9 {k_per_9:.1f} on {ip:.0f} IP, ~{expected_ks:.1f} Ks projected in {expected_ip:.1f} IP"
                    ),
                })
                break  # only one K prop per pitcher
    return picks


def _er_props(record: dict) -> list[dict]:
    """Ace pitcher to allow Under X earned runs."""
    picks: list[dict] = []
    for side in ("away", "home"):
        name = record.get(f"{side}_pitcher_name") or "TBD"
        if name in ("TBD", None):
            continue
        era = _safe_f(record.get(f"{side}_pitcher_era"))
        xera = _safe_f(record.get(f"{side}_pitcher_xera"))
        ip = _safe_f(record.get(f"{side}_pitcher_ip"))
        whip = _safe_f(record.get(f"{side}_pitcher_whip"))
        if (era is None and xera is None) or ip is None or ip < 25:
            continue
        effective_era = xera if xera is not None else era
        if effective_era is None or effective_era > 3.50:
            continue
        # Expected ER for ~5.5 IP
        expected_ip = 5.5
        expected_er = effective_era * expected_ip / 9.0
        # SD ≈ 1.4 ER per start
        # P(ER < 3.5) for elite starter is often 80%+
        for line in (3.5, 2.5):
            z = (line - 0.5 - expected_er) / 1.4
            prob_under = _normal_cdf(z)
            if prob_under >= 0.80:
                picks.append({
                    "type": "Earned Runs",
                    "side": side,
                    "player": name,
                    "player_id": record.get(f"{side}_pitcher_id"),
                    "game_pk": record.get("game_pk"),
                    "description": f"{name} Under {line} ER",
                    "line": line,
                    "probability": prob_under,
                    "max_fair_price_american": _prob_to_american(prob_under),
                    "rationale": (
                        f"{'xERA' if xera else 'ERA'} {effective_era:.2f}"
                        + (f", WHIP {whip:.2f}" if whip is not None else "")
                        + f", ~{expected_er:.1f} ER projected in {expected_ip:.1f} IP"
                    ),
                })
                break
    return picks


def _total_bases_props(record: dict) -> list[dict]:
    """Power hitters likely to record 2+ total bases (a homer, double, or two singles)."""
    picks: list[dict] = []
    for side, opposing_side in (("away", "home"), ("home", "away")):
        batters = record.get(f"{side}_batters", []) or []
        opp_p_hand = record.get(f"{opposing_side}_pitcher_hand")
        opp_p_name = record.get(f"{opposing_side}_pitcher_name") or "TBD"
        for i, b in enumerate(batters, 1):
            if i > 5:
                break
            slg = _safe_f(b.get("slg"))
            avg = _safe_f(b.get("avg"))
            ops = _safe_f(b.get("ops"))
            if slg is None or avg is None or slg < 0.420:
                continue
            pa = _safe_f(b.get("pa"), 0)
            if pa is None or pa < 50:
                continue
            # Approximate TB/AB ≈ SLG
            tb_per_ab = slg
            expected_ab = 4 if i <= 3 else 3.5
            expected_tb = tb_per_ab * expected_ab
            # Use Poisson approximation for TB count to estimate P(TB >= 2)
            # lambda = expected_tb
            lam = expected_tb
            # P(TB >= 2) = 1 - P(0) - P(1) = 1 - e^-lam - lam*e^-lam
            p_zero = math.exp(-lam)
            p_one = lam * math.exp(-lam)
            prob_2plus = 1 - p_zero - p_one
            # Cap at realistic ceiling
            prob_2plus = max(0.0, min(0.92, prob_2plus))
            if prob_2plus < 0.62:
                continue
            arsenal_slg = _safe_f(b.get("vs_arsenal_slg"))
            ral = [f"SLG {slg:.3f}", f"OPS {ops:.3f}" if ops else ""]
            if arsenal_slg is not None:
                ral.append(f"vs his arsenal SLG {arsenal_slg:.3f}")
            ral.append(f"~{expected_tb:.1f} TB expected")
            picks.append({
                "type": "Total Bases",
                "side": side,
                "player": b.get("name", "?"),
                "player_id": b.get("id"),
                "game_pk": record.get("game_pk"),
                "description": f"{b.get('name', '?')} Over 1.5 Total Bases (vs {opp_p_name})",
                "line": 1.5,
                "probability": prob_2plus,
                "max_fair_price_american": _prob_to_american(prob_2plus),
                "rationale": " · ".join(x for x in ral if x),
            })
    return picks


# ----- top-level -----

def generate_props(record: dict, max_picks: int = 3, min_prob: float = 0.8333) -> list[dict]:
    """Return up to max_picks high-confidence prop candidates for a game.

    Default min_prob = 5/6 (~83.3%) so picks would still be profitable at -500.
    """
    candidates: list[dict] = []
    candidates.extend(_hit_props(record))
    candidates.extend(_strikeout_props(record))
    candidates.extend(_er_props(record))
    candidates.extend(_total_bases_props(record))

    filtered = [p for p in candidates if p["probability"] >= min_prob]
    filtered.sort(key=lambda x: x["probability"], reverse=True)

    # De-duplicate by player+type so we don't recommend two markets on the same person
    seen = set()
    final: list[dict] = []
    for p in filtered:
        key = (p["player"], p["type"])
        if key in seen:
            continue
        seen.add(key)
        final.append(p)
        if len(final) >= max_picks:
            break
    return final


def build_parlay(picks: list[dict], legs: int = 2) -> dict:
    """Combine the top `legs` picks into a parlay with combined probability."""
    if len(picks) < legs:
        return {}
    parlay_legs = picks[:legs]
    combined_p = 1.0
    for p in parlay_legs:
        combined_p *= p["probability"]
    return {
        "legs": parlay_legs,
        "combined_probability": combined_p,
        "implied_american": _prob_to_american(combined_p),
    }


# ----- Lock picks (the daily "die-if-they-lose" picks) -----

def _stable_pick_id(target_date_iso: str, pick: dict) -> str:
    """Deterministic ID so settlement can match a pick across reloads."""
    import hashlib
    parts = [
        target_date_iso,
        str(pick.get("type", "")),
        str(pick.get("player_id") or pick.get("player") or ""),
        str(pick.get("game_pk") or ""),
        str(pick.get("line") if pick.get("line") is not None else ""),
        str(pick.get("market", "")),
        str(pick.get("label", "")),
    ]
    digest = hashlib.md5("|".join(parts).encode("utf-8")).hexdigest()
    return digest[:12]


def generate_lock_picks(records: list[dict],
                         target_date_iso: str = "",
                         max_picks: int = 3,
                         min_probability: float = 0.556,
                         stake: float = 10.0) -> list[dict]:
    """Top-N high-conviction picks across the whole slate, ranked by model
    probability. Default floor = 55.6% (fair price -125 American).

    Pool covers everything we generate probabilities for:
      - Player props (Hit, Total Bases, Strikeouts, Earned Runs)
      - ML / Run Line / Total legs (from _candidate_legs)

    De-dupe rule:
      - One pick per player_id (so Judge can't appear on both "Hit" and "TB")
      - One pick per (game_pk, market) for team markets
    """
    pool: list[dict] = []

    # Player-prop generators (already include player_id + game_pk)
    for r in records:
        pool.extend(_hit_props(r))
        pool.extend(_strikeout_props(r))
        pool.extend(_er_props(r))
        pool.extend(_total_bases_props(r))

    # Team markets from _candidate_legs (ML/RL/Total with book odds)
    for r in records:
        for leg in _candidate_legs(r):
            mp = leg.get("model_probability")
            if mp is None:
                continue
            pool.append({
                "type": leg["market"],
                "side": "team",
                "player": leg["label"],
                "player_id": None,
                "game_pk": leg.get("game_id"),
                "game_label": leg.get("game_label"),
                "label": leg["label"],
                "market": leg["market"],
                "description": f"{leg['label']}  ({fmt_american(leg.get('book_american'))})",
                "line": None,
                "probability": mp,
                "book_american": leg.get("book_american"),
                "max_fair_price_american": _prob_to_american(mp),
                "rationale": leg.get("rationale", ""),
            })

    # Filter and rank
    qualified = [p for p in pool if (p.get("probability") or 0) >= min_probability]
    qualified.sort(key=lambda p: p["probability"], reverse=True)

    # De-dupe
    seen_players: set = set()
    seen_team_markets: set = set()
    final: list[dict] = []
    for p in qualified:
        pid = p.get("player_id")
        if pid is not None:
            if pid in seen_players:
                continue
            seen_players.add(pid)
        else:
            key = (p.get("game_pk"), p.get("market"))
            if key in seen_team_markets:
                continue
            seen_team_markets.add(key)
        # Pricing / payout fields
        fair_american = p.get("max_fair_price_american")
        if fair_american is None:
            fair_american = _prob_to_american(p["probability"])
            p["max_fair_price_american"] = fair_american
        # Use the book price for payout if we have it; otherwise the fair price
        price_for_payout = p.get("book_american") if p.get("book_american") is not None else fair_american
        p["payout_on_10"] = payout_on_stake(price_for_payout, stake)
        p["stake_usd"] = stake
        p["pick_id"] = _stable_pick_id(target_date_iso, p)
        p["status"] = "pending"
        final.append(p)
        if len(final) >= max_picks:
            break
    return final


def fmt_american(american) -> str:
    if american is None:
        return "—"
    try:
        a = int(round(float(american)))
        return f"+{a}" if a > 0 else str(a)
    except (TypeError, ValueError):
        return "—"


# ----- Analyst-style parlay ("Jamie's Plays") -----

def _american_to_decimal(american) -> Optional[float]:
    if american is None:
        return None
    try:
        a = float(american)
    except (TypeError, ValueError):
        return None
    if a > 0:
        return 1 + a / 100.0
    return 1 + 100.0 / abs(a)


def _decimal_to_american(d: float) -> int:
    if d <= 1.0:
        return 0
    if d >= 2.0:
        return int(round((d - 1) * 100))
    return int(round(-100 / (d - 1)))


def _american_to_prob(american) -> Optional[float]:
    if american is None:
        return None
    try:
        a = float(american)
    except (TypeError, ValueError):
        return None
    if a > 0:
        return 100.0 / (a + 100.0)
    return -a / (-a + 100.0)


def payout_on_stake(american, stake: float = 10.0) -> Optional[float]:
    """Total return (stake + profit) on a wager at the given American odds.

    E.g. payout_on_stake(+150, 10) = 25.0   ($10 risk wins $15 profit)
         payout_on_stake(-200, 10) = 15.0   ($10 risk wins $5 profit)
    """
    decimal = _american_to_decimal(american)
    if decimal is None:
        return None
    return stake * decimal


def _candidate_legs(record: dict) -> list[dict]:
    """Score each available market as a possible parlay leg.

    Each candidate carries the model's win probability, the book's implied
    probability, the edge, and the game identification (so cross-game parlay
    builders can refuse two legs from the same game).
    """
    legs: list[dict] = []
    home = record.get("home_team", "")
    away = record.get("away_team", "")
    game_id = record.get("game_pk")
    game_label = f"{away} @ {home}"

    def add(market, label, model_p, book_american, rationale):
        if model_p is None or book_american is None:
            return
        book_p = _american_to_prob(book_american)
        if book_p is None:
            return
        decimal = _american_to_decimal(book_american)
        edge = model_p - book_p
        legs.append({
            "market": market,
            "label": label,
            "game_id": game_id,
            "game_label": game_label,
            "model_probability": model_p,
            "book_american": int(round(float(book_american))),
            "book_implied": book_p,
            "book_decimal": decimal,
            "edge": edge,
            "rationale": rationale,
        })

    # Moneylines
    add(
        "ML", f"{home} ML",
        record.get("pred_home_win_pct"),
        record.get("moneyline_home"),
        f"Model favors {home} ({(record.get('pred_home_win_pct') or 0) * 100:.0f}%) vs market.",
    )
    add(
        "ML", f"{away} ML",
        record.get("pred_away_win_pct"),
        record.get("moneyline_away"),
        f"Model favors {away} ({(record.get('pred_away_win_pct') or 0) * 100:.0f}%) vs market.",
    )
    # Run lines
    add(
        "RL", f"{home} -1.5",
        record.get("pred_cover_home_pct"),
        record.get("run_line_home_price"),
        f"{home} expected margin {record.get('pred_margin', 0):+.1f} runs vs -1.5 line.",
    )
    add(
        "RL", f"{away} +1.5",
        record.get("pred_cover_away_pct"),
        record.get("run_line_away_price"),
        f"{away} only needs to lose by 1; model margin {record.get('pred_margin', 0):+.1f}.",
    )
    # Totals
    pred_total = record.get("pred_total")
    vegas_total = record.get("total")
    if pred_total is not None and vegas_total is not None:
        add(
            "Total", f"Over {vegas_total}",
            record.get("pred_over_pct"),
            record.get("total_over_price"),
            f"Model projects {pred_total:.1f} runs vs line {vegas_total:.1f}.",
        )
        add(
            "Total", f"Under {vegas_total}",
            record.get("pred_under_pct"),
            record.get("total_under_price"),
            f"Model projects {pred_total:.1f} runs vs line {vegas_total:.1f}.",
        )
    return legs


def _best_prob_combo(candidates: list[dict], n: int, min_decimal: float,
                      max_decimal: Optional[float] = None) -> Optional[tuple]:
    """Pick n-leg combo with HIGHEST combined model probability that hits the
    [min_decimal, max_decimal] window for combined book decimal.

    Always dedupes by (game_id, market) to prevent contradictions:
      - Same-game Home ML + Away ML  (only one team wins)
      - Same-game Home -1.5 + Away +1.5 (mutually exclusive cover)
      - Same-game Over + Under (one of the two always loses)

    Allows multiple legs from the SAME game on DIFFERENT markets — that's a
    same-game parlay (ML + Total + RL) and is permitted.
    """
    from itertools import combinations
    best = None
    for combo in combinations(candidates, n):
        # Dedup: no two legs on the same (game, market) pair
        seen: set = set()
        ok = True
        for c in combo:
            key = (c.get("game_id"), c.get("market"))
            if key in seen:
                ok = False
                break
            seen.add(key)
        if not ok:
            continue
        d = 1.0
        for c in combo:
            d *= c["book_decimal"]
        if d < min_decimal:
            continue
        if max_decimal is not None and d > max_decimal:
            continue
        prob = 1.0
        for c in combo:
            prob *= c["model_probability"]
        if best is None or prob > best[1]:
            best = (combo, prob, d)
    return best


def build_jamies_play(record: dict,
                       min_payout_american: int = 100,
                       max_payout_american: int = 400,
                       preferred_min_edge: float = 0.01) -> dict:
    """Per-game parlay with positive edge per leg, COMBINED payout in [+100, +400].

    The max bound is the fix for runaway combined prices — without it, the
    engine would happily pick two +500 legs and proudly display +3500. With
    the +400 cap, only realistic 2-3-leg combos surface.
    """
    candidates = _candidate_legs(record)
    if not candidates:
        return {}

    min_decimal = _american_to_decimal(min_payout_american) or 2.0
    max_decimal = _american_to_decimal(max_payout_american) or 5.0

    edged = [c for c in candidates if c.get("edge") is not None and c["edge"] >= preferred_min_edge]
    chosen = None
    fallback_used = False
    for n in (2, 3):
        if len(edged) >= n:
            c = _best_prob_combo(edged, n, min_decimal, max_decimal)
            if c:
                chosen = c
                break

    if not chosen:
        for n in (2, 3):
            if len(candidates) >= n:
                c = _best_prob_combo(candidates, n, min_decimal, max_decimal)
                if c:
                    chosen = c
                    fallback_used = True
                    break

    if not chosen:
        return {}

    combo, _score, decimal_odds = chosen
    combined_model_p = 1.0
    edge_sum = 0.0
    for c in combo:
        combined_model_p *= c["model_probability"]
        edge_sum += c.get("edge") or 0.0
    american = _decimal_to_american(decimal_odds)
    return {
        "legs": list(combo),
        "combined_model_probability": combined_model_p,
        "combined_book_decimal": decimal_odds,
        "combined_book_american": american,
        "payout_on_10": payout_on_stake(american, 10.0),
        "total_edge": edge_sum,
        "min_payout_target_american": min_payout_american,
        "max_payout_target_american": max_payout_american,
        "fallback_no_edge": fallback_used,
    }


def build_jp_mulligan_slate(records: list[dict],
                             min_payout_american: int = -150,
                             max_parlays: int = 5,
                             max_legs_per_parlay: int = 5,
                             min_combined_probability: float = 0.20) -> dict:
    """Slate-wide JP Mulligan's Safety Chips — up to N parlays of 2-5 legs.

    Rules per parlay:
      - 2 to `max_legs_per_parlay` legs
      - Same-game legs allowed (different markets); contradictory legs blocked
        by (game, market) dedup inside _best_prob_combo
      - Combined American payout >= -150 (decimal >= 1.667 by default)
      - Ranked by combined model probability
      - A leg used in one parlay is not reused in another

    For tractability, candidates are truncated to the top 40 by individual
    model probability before exhaustive combination search.
    """
    pool: list[dict] = []
    for r in records:
        pool.extend(_candidate_legs(r))
    if len(pool) < 2:
        return {"parlays": [], "min_payout_target_american": min_payout_american}

    min_decimal = _american_to_decimal(min_payout_american) or 1.667

    parlays: list[dict] = []
    available = list(pool)

    for _ in range(max_parlays):
        # Truncate to top-40 by probability for combinatorial tractability when
        # we go up to 5 legs (C(40,5) = 658k, fast).
        ranked = sorted(available, key=lambda c: c.get("model_probability", 0), reverse=True)[:40]
        chosen = None
        best_overall = None  # (combo, prob, d, n)
        for n in range(2, max_legs_per_parlay + 1):
            if len(ranked) < n:
                continue
            c = _best_prob_combo(ranked, n, min_decimal)
            if not c:
                continue
            combo, prob, d = c
            if best_overall is None or prob > best_overall[1]:
                best_overall = (combo, prob, d, n)
        if best_overall is None:
            break
        combo, prob, decimal_odds, _n = best_overall
        if prob < min_combined_probability:
            break
        american = _decimal_to_american(decimal_odds)
        parlays.append({
            "legs": list(combo),
            "combined_model_probability": prob,
            "combined_book_decimal": decimal_odds,
            "combined_book_american": american,
            "payout_on_10": payout_on_stake(american, 10.0),
        })
        used_ids = {id(c) for c in combo}
        available = [c for c in available if id(c) not in used_ids]

    return {
        "parlays": parlays,
        "min_payout_target_american": min_payout_american,
        "max_parlays_target": max_parlays,
        "max_legs_per_parlay": max_legs_per_parlay,
    }


# ----- Home run parlay of the day -----

def _hr_prob_per_pa(batter_hr_per_pa: float, pitcher_hr_per_9: Optional[float],
                     park_hr_factor: float, temp_f: Optional[float],
                     batter_slg_vs_arsenal: Optional[float],
                     batter_iso: Optional[float]) -> float:
    """Probability a batter homers in any single PA. League avg ≈ 3.3% per PA."""
    base = max(0.005, min(0.10, batter_hr_per_pa))
    # Pitcher factor: HR/9 of 1.0 is roughly league avg; pitcher with 1.5 HR/9 boosts ~25%
    pitcher_factor = 1.0
    if pitcher_hr_per_9 is not None and pitcher_hr_per_9 > 0:
        pitcher_factor = max(0.7, min(1.6, pitcher_hr_per_9 / 1.10))
    # Park factor
    park_factor = max(0.8, min(1.3, park_hr_factor))
    # Temperature: warmer air → ball travels farther. +1% per °F above 70.
    temp_factor = 1.0
    if temp_f is not None:
        temp_factor = max(0.92, min(1.10, 1.0 + (temp_f - 70.0) * 0.005))
    # Arsenal SLG: if batter slugs better than their season norm vs this guy's pitches, nudge up
    arsenal_factor = 1.0
    if batter_slg_vs_arsenal is not None and batter_iso is not None:
        # ISO + AVG = SLG, so league-avg SLG ≈ .410. A SLG of .500 vs this arsenal is +20%
        arsenal_factor = max(0.85, min(1.25, batter_slg_vs_arsenal / 0.410))
    return base * pitcher_factor * park_factor * temp_factor * arsenal_factor


def _score_hr_candidate(record: dict, side: str, batter: dict) -> Optional[dict]:
    opposing_side = "home" if side == "away" else "away"
    hr = _safe_f(batter.get("hr"))
    pa = _safe_f(batter.get("pa"))
    if hr is None or pa is None or pa < 60:
        return None
    iso = None
    slg = _safe_f(batter.get("slg"))
    avg = _safe_f(batter.get("avg"))
    if slg is not None and avg is not None:
        iso = slg - avg
    if hr / pa < 0.025:
        # Below ~4% HR rate per PA → not a "power" hitter
        return None

    pitcher_hr9 = _safe_f(record.get(f"{opposing_side}_pitcher_hr_per_9"))
    park_hr_factor = _safe_f(record.get("pred_park_hr_factor"), 1.0)
    temp_f = _safe_f(record.get("temp_f"))
    batter_slg_vs_arsenal = _safe_f(batter.get("vs_arsenal_slg"))

    p_per_pa = _hr_prob_per_pa(
        batter_hr_per_pa=hr / pa,
        pitcher_hr_per_9=pitcher_hr9,
        park_hr_factor=park_hr_factor,
        temp_f=temp_f,
        batter_slg_vs_arsenal=batter_slg_vs_arsenal,
        batter_iso=iso,
    )
    # Expected PAs in a full game ≈ 4
    p_any_hr = 1 - (1 - p_per_pa) ** 4

    confluences = []
    if pitcher_hr9 is not None and pitcher_hr9 >= 1.40:
        confluences.append(f"opposing SP HR/9 {pitcher_hr9:.2f}")
    if park_hr_factor >= 1.07:
        confluences.append(f"park HR factor {park_hr_factor:.2f}")
    if temp_f is not None and temp_f >= 78:
        confluences.append(f"{int(temp_f)}°F (ball flies)")
    if batter_slg_vs_arsenal is not None and batter_slg_vs_arsenal >= 0.500:
        confluences.append(f"SLG .{int(batter_slg_vs_arsenal*1000):03d} vs his arsenal")
    if iso is not None and iso >= 0.220:
        confluences.append(f"ISO .{int(iso*1000):03d}")

    return {
        "player": batter.get("name", "?"),
        "side": side,
        "game": f"{record.get('away_team')} @ {record.get('home_team')}",
        "opposing_pitcher": record.get(f"{opposing_side}_pitcher_name", "?"),
        "hr_per_pa_season": hr / pa,
        "model_hr_probability": p_any_hr,
        "confluences": confluences,
    }


def build_home_run_parlay(records: list[dict], min_legs: int = 2, max_legs: int = 5,
                           min_prob_per_leg: float = 0.13) -> dict:
    """Build the home-run parlay of the day from the strongest confluence candidates."""
    candidates: list[dict] = []
    for r in records:
        for side in ("away", "home"):
            batters = r.get(f"{side}_batters", []) or []
            for b in batters:
                c = _score_hr_candidate(r, side, b)
                if c and c["model_hr_probability"] >= min_prob_per_leg:
                    candidates.append(c)
    if not candidates:
        return {}
    # De-dupe by player and sort by probability
    seen = set()
    unique: list[dict] = []
    for c in sorted(candidates, key=lambda x: x["model_hr_probability"], reverse=True):
        if c["player"] in seen:
            continue
        seen.add(c["player"])
        unique.append(c)
    # Pick legs: take top until either max_legs or probability drops below threshold
    legs = unique[:max_legs]
    if len(legs) < min_legs:
        return {}
    # Combined probability — assume independence
    combined_p = 1.0
    for L in legs:
        combined_p *= L["model_hr_probability"]
    implied = _prob_to_american(combined_p)
    return {
        "legs": legs,
        "combined_probability": combined_p,
        "implied_american": implied,
        "payout_on_10": payout_on_stake(implied, 10.0),
    }
