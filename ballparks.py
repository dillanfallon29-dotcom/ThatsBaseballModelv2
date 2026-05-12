"""
Static MLB ballpark data: team-id -> stadium name + coordinates.

Coordinates are the rough centroid of each park (good enough for weather forecasts).
Team IDs match MLB StatsAPI team IDs.
"""

from __future__ import annotations

PARKS: dict[int, dict] = {
    108: {"team": "Los Angeles Angels",     "park": "Angel Stadium",            "lat": 33.8003, "lon": -117.8827, "tz": "America/Los_Angeles", "roof": "open",        "run_factor": 1.00, "hr_factor": 1.04},
    109: {"team": "Arizona Diamondbacks",   "park": "Chase Field",              "lat": 33.4453, "lon": -112.0667, "tz": "America/Phoenix",     "roof": "retractable", "run_factor": 1.04, "hr_factor": 1.06},
    110: {"team": "Baltimore Orioles",      "park": "Oriole Park at Camden Yards", "lat": 39.2839, "lon": -76.6217, "tz": "America/New_York",  "roof": "open",        "run_factor": 1.03, "hr_factor": 1.10},
    111: {"team": "Boston Red Sox",         "park": "Fenway Park",              "lat": 42.3467, "lon": -71.0972, "tz": "America/New_York",    "roof": "open",        "run_factor": 1.06, "hr_factor": 0.96},
    112: {"team": "Chicago Cubs",           "park": "Wrigley Field",            "lat": 41.9484, "lon": -87.6553, "tz": "America/Chicago",     "roof": "open",        "run_factor": 1.00, "hr_factor": 1.05},
    113: {"team": "Cincinnati Reds",        "park": "Great American Ball Park", "lat": 39.0975, "lon": -84.5069, "tz": "America/New_York",    "roof": "open",        "run_factor": 1.08, "hr_factor": 1.18},
    114: {"team": "Cleveland Guardians",    "park": "Progressive Field",        "lat": 41.4962, "lon": -81.6852, "tz": "America/New_York",    "roof": "open",        "run_factor": 0.98, "hr_factor": 0.95},
    115: {"team": "Colorado Rockies",       "park": "Coors Field",              "lat": 39.7559, "lon": -104.9942, "tz": "America/Denver",      "roof": "open",        "run_factor": 1.20, "hr_factor": 1.15},
    116: {"team": "Detroit Tigers",         "park": "Comerica Park",            "lat": 42.3390, "lon": -83.0485, "tz": "America/New_York",    "roof": "open",        "run_factor": 0.96, "hr_factor": 0.92},
    117: {"team": "Houston Astros",         "park": "Daikin Park",              "lat": 29.7572, "lon": -95.3553, "tz": "America/Chicago",     "roof": "retractable", "run_factor": 1.02, "hr_factor": 1.06},
    118: {"team": "Kansas City Royals",     "park": "Kauffman Stadium",         "lat": 39.0517, "lon": -94.4803, "tz": "America/Chicago",     "roof": "open",        "run_factor": 0.99, "hr_factor": 0.92},
    119: {"team": "Los Angeles Dodgers",    "park": "Dodger Stadium",           "lat": 34.0739, "lon": -118.2400, "tz": "America/Los_Angeles", "roof": "open",        "run_factor": 0.97, "hr_factor": 1.02},
    120: {"team": "Washington Nationals",   "park": "Nationals Park",           "lat": 38.8730, "lon": -77.0074, "tz": "America/New_York",    "roof": "open",        "run_factor": 1.01, "hr_factor": 1.04},
    121: {"team": "New York Mets",          "park": "Citi Field",               "lat": 40.7571, "lon": -73.8458, "tz": "America/New_York",    "roof": "open",        "run_factor": 0.97, "hr_factor": 0.95},
    133: {"team": "Athletics",              "park": "Sutter Health Park",       "lat": 38.5803, "lon": -121.5133, "tz": "America/Los_Angeles", "roof": "open",        "run_factor": 1.00, "hr_factor": 1.00},
    134: {"team": "Pittsburgh Pirates",     "park": "PNC Park",                 "lat": 40.4469, "lon": -80.0057, "tz": "America/New_York",    "roof": "open",        "run_factor": 0.96, "hr_factor": 0.90},
    135: {"team": "San Diego Padres",       "park": "Petco Park",               "lat": 32.7073, "lon": -117.1566, "tz": "America/Los_Angeles", "roof": "open",        "run_factor": 0.93, "hr_factor": 0.92},
    136: {"team": "Seattle Mariners",       "park": "T-Mobile Park",            "lat": 47.5914, "lon": -122.3325, "tz": "America/Los_Angeles", "roof": "retractable", "run_factor": 0.93, "hr_factor": 0.89},
    137: {"team": "San Francisco Giants",   "park": "Oracle Park",              "lat": 37.7786, "lon": -122.3893, "tz": "America/Los_Angeles", "roof": "open",        "run_factor": 0.92, "hr_factor": 0.83},
    138: {"team": "St. Louis Cardinals",    "park": "Busch Stadium",            "lat": 38.6226, "lon": -90.1928, "tz": "America/Chicago",     "roof": "open",        "run_factor": 0.97, "hr_factor": 0.92},
    139: {"team": "Tampa Bay Rays",         "park": "Tropicana Field",          "lat": 27.7682, "lon": -82.6534, "tz": "America/New_York",    "roof": "dome",        "run_factor": 0.96, "hr_factor": 0.93},
    140: {"team": "Texas Rangers",          "park": "Globe Life Field",         "lat": 32.7473, "lon": -97.0844, "tz": "America/Chicago",     "roof": "retractable", "run_factor": 1.04, "hr_factor": 1.10},
    141: {"team": "Toronto Blue Jays",      "park": "Rogers Centre",            "lat": 43.6414, "lon": -79.3894, "tz": "America/Toronto",     "roof": "retractable", "run_factor": 1.02, "hr_factor": 1.08},
    142: {"team": "Minnesota Twins",        "park": "Target Field",             "lat": 44.9817, "lon": -93.2776, "tz": "America/Chicago",     "roof": "open",        "run_factor": 1.00, "hr_factor": 0.97},
    143: {"team": "Philadelphia Phillies",  "park": "Citizens Bank Park",       "lat": 39.9061, "lon": -75.1665, "tz": "America/New_York",    "roof": "open",        "run_factor": 1.03, "hr_factor": 1.10},
    144: {"team": "Atlanta Braves",         "park": "Truist Park",              "lat": 33.8908, "lon": -84.4678, "tz": "America/New_York",    "roof": "open",        "run_factor": 1.02, "hr_factor": 1.04},
    145: {"team": "Chicago White Sox",      "park": "Rate Field",               "lat": 41.8300, "lon": -87.6339, "tz": "America/Chicago",     "roof": "open",        "run_factor": 1.01, "hr_factor": 1.05},
    146: {"team": "Miami Marlins",          "park": "loanDepot park",           "lat": 25.7781, "lon": -80.2197, "tz": "America/New_York",    "roof": "retractable", "run_factor": 0.94, "hr_factor": 0.91},
    147: {"team": "New York Yankees",       "park": "Yankee Stadium",           "lat": 40.8296, "lon": -73.9262, "tz": "America/New_York",    "roof": "open",        "run_factor": 1.04, "hr_factor": 1.12},
    158: {"team": "Milwaukee Brewers",      "park": "American Family Field",    "lat": 43.0280, "lon": -87.9712, "tz": "America/Chicago",     "roof": "retractable", "run_factor": 1.00, "hr_factor": 1.07},
}


def for_team(team_id: int) -> dict | None:
    """Return park info for a given home team ID, or None if unknown."""
    return PARKS.get(team_id)
