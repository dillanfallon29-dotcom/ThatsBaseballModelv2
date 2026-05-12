"""
Opening-odds persistence.

The Odds API free tier doesn't include historical odds, so we capture the first
odds snapshot of each day on disk and treat that as the "opening" line. Each
subsequent refresh keeps the persisted opening line and updates the current.
"""

from __future__ import annotations

import json
import os
from datetime import date
from typing import Optional


CACHE_DIR = "cache"


def _path(target: date) -> str:
    return os.path.join(CACHE_DIR, f"opening_odds_{target.isoformat()}.json")


def load(target: date) -> list[dict]:
    """Return the persisted opening-odds list for the date, or [] if none yet."""
    p = _path(target)
    if not os.path.exists(p):
        return []
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return []


def save_if_missing(target: date, odds_list: list[dict]) -> bool:
    """Persist `odds_list` only if no opening snapshot exists for this date.

    Returns True if a new opening snapshot was written, False if one already
    existed (i.e. this call did not overwrite).
    """
    if not odds_list:
        return False
    p = _path(target)
    if os.path.exists(p):
        return False
    os.makedirs(CACHE_DIR, exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(odds_list, f, indent=2)
    return True


def reset(target: date) -> bool:
    """Delete the cached opening snapshot for `target` (e.g., for a manual reset)."""
    p = _path(target)
    if not os.path.exists(p):
        return False
    try:
        os.remove(p)
        return True
    except OSError:
        return False
