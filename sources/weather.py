"""OpenWeatherMap client — forecast at ballpark coordinates for first pitch."""

from __future__ import annotations

import os
from datetime import datetime
from typing import Optional

import requests


BASE = "https://api.openweathermap.org/data/2.5"
TIMEOUT = 15
UA = {"User-Agent": "Mozilla/5.0 (mlb_tonight.py)"}


class WeatherError(Exception):
    pass


def fetch_forecast(lat: float, lon: float, first_pitch_dt: Optional[datetime],
                    api_key: Optional[str] = None) -> dict:
    key = api_key or os.environ.get("OPENWEATHER_API_KEY", "").strip()
    if not key:
        raise WeatherError("OPENWEATHER_API_KEY not set")

    # 5-day/3-hour forecast (free tier) — pick the entry closest to first pitch.
    resp = requests.get(
        f"{BASE}/forecast",
        params={"lat": lat, "lon": lon, "appid": key, "units": "imperial"},
        timeout=TIMEOUT,
        headers=UA,
    )
    if resp.status_code == 401:
        raise WeatherError("Invalid OPENWEATHER_API_KEY (new keys take ~10 min to activate)")
    resp.raise_for_status()
    payload = resp.json()
    entries = payload.get("list", [])
    if not entries:
        return {}

    target_ts = first_pitch_dt.timestamp() if first_pitch_dt else datetime.utcnow().timestamp()
    best = min(entries, key=lambda e: abs(e.get("dt", 0) - target_ts))
    main = best.get("main", {})
    wind = best.get("wind", {})
    weather = (best.get("weather") or [{}])[0]
    return {
        "temp_f": main.get("temp"),
        "feels_like_f": main.get("feels_like"),
        "humidity_pct": main.get("humidity"),
        "wind_speed_mph": wind.get("speed"),
        "wind_dir_deg": wind.get("deg"),
        "wind_dir_cardinal": _to_cardinal(wind.get("deg")),
        "wind_gust_mph": wind.get("gust"),
        "clouds_pct": (best.get("clouds") or {}).get("all"),
        "condition": weather.get("main"),
        "description": weather.get("description"),
        "pop": best.get("pop"),  # precipitation probability 0-1
        "forecast_dt_iso": best.get("dt_txt"),
    }


def _to_cardinal(deg: Optional[float]) -> str:
    if deg is None:
        return ""
    dirs = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
            "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]
    idx = int((deg / 22.5) + 0.5) % 16
    return dirs[idx]
