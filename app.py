"""
Streamlit UI for the MLB Tonight slate.

Tabs:
  Overview      slate table + matchup cards (now with inline BvP dropdown)
  Pitchers      full season + advanced stat line
  Hitters       lineup with season stats, L/R splits, head-to-head BvP
  Lines         opening vs current odds (ML / run line / total)
  Projections   run-expectancy model + win prob + edge vs Vegas
  Conditions    weather, park, umpire
  Logs          source warnings + cross-check notes

Run:  streamlit run app.py
"""

from __future__ import annotations

import csv
import io
import json
import math
from datetime import date
from typing import Any

import pandas as pd
import streamlit as st

from sources import mlb_statsapi as mlb
from sources import savant
from sources import fangraphs as fg
from props import payout_on_stake
import pnl
from slate import (
    SlateOptions, all_columns, build_slate,
    PITCHER_FIELDS, BETTING_FIELDS, WEATHER_FIELDS, UMPIRE_FIELDS,
)


DASH = "---"

st.set_page_config(page_title="MLB Tonight", layout="wide", initial_sidebar_state="expanded")

STARK_CSS = """
<style>
:root {
    --stark-cyan: #00d4ff;
    --stark-cyan-dim: #008db3;
    --stark-cyan-glow: rgba(0, 212, 255, 0.4);
    --stark-gold: #fcc419;
    --stark-bg: #06080d;
    --stark-card: #0f1420;
    --stark-border: #1e2a3d;
    --stark-text: #eaf2ff;
    --stark-text-dim: #8a9bb5;
    --stark-good: #2ecc71;
    --stark-bad: #ff3b30;
}

html, body, [class*="css"], .stApp { color: var(--stark-text); font-weight: 600; }
p, span, div, li, a, label { font-weight: 600 !important; }
section.main > div.block-container { padding-top: 1.5rem; padding-bottom: 4rem; max-width: 1400px; }
header[data-testid="stHeader"] { background: transparent; }

/* Title */
h1 {
    font-family: 'Courier New', monospace !important;
    color: var(--stark-cyan) !important;
    text-shadow: 0 0 14px var(--stark-cyan-glow);
    letter-spacing: 0.18em;
    text-transform: uppercase;
    border-bottom: 1px solid var(--stark-border);
    padding-bottom: 0.6rem;
    margin-bottom: 0.4rem !important;
    font-weight: 700 !important;
}
h2, h3 {
    font-family: 'Courier New', monospace !important;
    color: var(--stark-text) !important;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    font-weight: 700 !important;
}
h2 { color: var(--stark-gold) !important; font-size: 1.1rem !important; }
h3 { font-size: 0.95rem !important; }

/* Big pitcher name in matchup card */
.pitcher-name-large {
    color: var(--stark-cyan);
    font-family: 'Courier New', monospace;
    font-size: 1.7rem;
    font-weight: 800;
    letter-spacing: 0.03em;
    text-shadow: 0 0 12px var(--stark-cyan-glow);
    margin: 4px 0 2px 0;
    line-height: 1.1;
}
.pitcher-sub {
    color: var(--stark-text-dim);
    font-family: 'Courier New', monospace;
    font-size: 0.78rem;
    font-weight: 600;
    letter-spacing: 0.12em;
    text-transform: uppercase;
    margin-bottom: 10px;
}
.team-label {
    color: var(--stark-text-dim);
    font-family: 'Courier New', monospace;
    font-size: 0.7rem;
    font-weight: 700;
    letter-spacing: 0.22em;
    text-transform: uppercase;
}

/* Tabs */
.stTabs [data-baseweb="tab-list"] {
    border-bottom: 1px solid var(--stark-border);
    gap: 0;
    margin-bottom: 1rem;
}
.stTabs [data-baseweb="tab"] {
    color: var(--stark-text-dim) !important;
    font-family: 'Courier New', monospace !important;
    font-size: 0.74rem !important;
    text-transform: uppercase;
    letter-spacing: 0.22em;
    padding: 10px 18px !important;
    background: transparent !important;
    font-weight: 700 !important;
}
.stTabs [aria-selected="true"] {
    color: var(--stark-cyan) !important;
    border-bottom: 2px solid var(--stark-cyan) !important;
}

/* Metrics — bolder, glowy */
[data-testid="stMetric"] {
    background: linear-gradient(135deg, #0f1420 0%, #0a0e18 100%);
    border: 1px solid var(--stark-border);
    border-radius: 4px;
    padding: 10px 14px;
}
[data-testid="stMetricLabel"] {
    color: var(--stark-text-dim) !important;
    font-size: 0.65rem !important;
    text-transform: uppercase;
    letter-spacing: 0.18em;
    font-family: 'Courier New', monospace !important;
    font-weight: 700 !important;
}
[data-testid="stMetricValue"] {
    color: var(--stark-cyan) !important;
    font-family: 'Courier New', monospace !important;
    font-weight: 800 !important;
    text-shadow: 0 0 8px var(--stark-cyan-glow);
    font-size: 1.5rem !important;
}
[data-testid="stMetricDelta"] {
    font-family: 'Courier New', monospace !important;
    font-size: 0.72rem !important;
    font-weight: 700 !important;
}

/* DataFrames */
.stDataFrame { border: 1px solid var(--stark-border); border-radius: 4px; }
.stDataFrame thead th {
    background: var(--stark-card) !important;
    color: var(--stark-cyan) !important;
    font-family: 'Courier New', monospace !important;
    text-transform: uppercase !important;
    letter-spacing: 0.08em !important;
    font-size: 0.72rem !important;
    font-weight: 700 !important;
    border-bottom: 1px solid var(--stark-border) !important;
}
.stDataFrame tbody td {
    color: var(--stark-text) !important;
    font-family: 'Courier New', monospace !important;
    font-size: 0.84rem !important;
    font-weight: 700 !important;
}

/* Expanders */
.streamlit-expanderHeader, [data-testid="stExpander"] summary {
    background: var(--stark-card) !important;
    border: 1px solid var(--stark-border) !important;
    border-radius: 4px !important;
    font-family: 'Courier New', monospace !important;
    color: var(--stark-text) !important;
    text-transform: uppercase;
    letter-spacing: 0.08em;
    font-size: 0.88rem !important;
    font-weight: 700 !important;
}
[data-testid="stExpander"] {
    border: 1px solid var(--stark-border) !important;
    border-radius: 4px;
    background: rgba(15, 20, 32, 0.5);
    margin-bottom: 8px;
}

/* Buttons */
.stButton > button {
    background: transparent !important;
    color: var(--stark-cyan) !important;
    border: 1px solid var(--stark-cyan-dim) !important;
    font-family: 'Courier New', monospace !important;
    letter-spacing: 0.18em !important;
    text-transform: uppercase !important;
    font-size: 0.78rem !important;
    font-weight: 700 !important;
}
.stButton > button:hover {
    background: rgba(0, 212, 255, 0.08) !important;
    border-color: var(--stark-cyan) !important;
    box-shadow: 0 0 12px var(--stark-cyan-glow);
}
.stDownloadButton > button {
    background: transparent !important;
    color: var(--stark-gold) !important;
    border: 1px solid var(--stark-gold) !important;
    font-family: 'Courier New', monospace !important;
    letter-spacing: 0.18em !important;
    text-transform: uppercase !important;
    font-weight: 700 !important;
}

/* Sidebar */
[data-testid="stSidebar"] {
    background: #050709 !important;
    border-right: 1px solid var(--stark-border);
}
[data-testid="stSidebar"] h2 { color: var(--stark-cyan) !important; }

/* Captions */
[data-testid="stCaptionContainer"] {
    color: var(--stark-text-dim) !important;
    font-family: 'Courier New', monospace !important;
    letter-spacing: 0.05em;
    font-weight: 500;
}

/* Hitter row */
.hitter-row {
    background: var(--stark-card);
    border: 1px solid var(--stark-border);
    border-left: 3px solid var(--stark-cyan-dim);
    padding: 8px 12px;
    margin-bottom: 6px;
    font-family: 'Courier New', monospace;
    font-size: 0.82rem;
    font-weight: 600;
}
.hitter-row.hot  { border-left-color: var(--stark-good); }
.hitter-row.cold { border-left-color: var(--stark-bad); }
.hitter-row .hitter-name { color: var(--stark-cyan); font-weight: 800; font-size: 0.95rem; }
.hitter-row .hitter-pos { color: var(--stark-text-dim); font-size: 0.72rem; margin-left: 6px; font-weight: 600; }
.hitter-row .hitter-stats { color: var(--stark-text); margin-top: 2px; font-weight: 600; }
.hitter-row .hitter-bvp { color: var(--stark-gold); margin-top: 2px; font-weight: 700; }
.hitter-row .hitter-split { color: var(--stark-text-dim); margin-top: 2px; font-weight: 600; }
.hitter-row .hitter-arsenal { color: #9be7ff; margin-top: 2px; font-weight: 700; }

/* Arsenal table */
.arsenal-table {
    width: 100%;
    border-collapse: collapse;
    font-family: 'Courier New', monospace;
    font-size: 0.78rem;
    margin-top: 4px;
}
.arsenal-table th {
    color: var(--stark-text-dim);
    text-align: right;
    padding: 2px 8px;
    border-bottom: 1px solid var(--stark-border);
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.08em;
    font-size: 0.65rem;
}
.arsenal-table th:first-child { text-align: left; }
.arsenal-table td {
    color: var(--stark-text);
    text-align: right;
    padding: 3px 8px;
    border-bottom: 1px solid rgba(30, 42, 61, 0.5);
    font-weight: 600;
}
.arsenal-table td:first-child { color: var(--stark-cyan); font-weight: 700; text-align: left; }

/* Status pill */
.status-pill {
    display: inline-block;
    padding: 3px 10px;
    border-radius: 2px;
    font-family: 'Courier New', monospace;
    font-size: 0.65rem;
    text-transform: uppercase;
    letter-spacing: 0.18em;
    font-weight: 700;
}
.status-confirmed { background: rgba(46, 204, 113, 0.18); color: var(--stark-good); border: 1px solid var(--stark-good); }
.status-projected { background: rgba(252, 196, 25, 0.14); color: var(--stark-gold); border: 1px solid var(--stark-gold); }
.status-previous  { background: rgba(0, 212, 255, 0.12); color: var(--stark-cyan); border: 1px solid var(--stark-cyan-dim); }
.status-pending   { background: rgba(138, 155, 181, 0.15); color: var(--stark-text-dim); border: 1px solid var(--stark-text-dim); }

/* Projection card */
.proj-card {
    background: linear-gradient(135deg, #0f1420 0%, #0a0e18 100%);
    border: 1px solid var(--stark-border);
    border-left: 3px solid var(--stark-gold);
    border-radius: 4px;
    padding: 14px 18px;
    margin-bottom: 10px;
    font-family: 'Courier New', monospace;
}
.proj-card.bet-good { border-left-color: var(--stark-good); }
.proj-card.bet-bad  { border-left-color: var(--stark-bad); border-left-width: 1px; }
.proj-card .proj-game {
    color: var(--stark-cyan);
    font-size: 1.0rem;
    font-weight: 800;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    margin-bottom: 8px;
}
.proj-card .proj-line { color: var(--stark-text); font-size: 0.85rem; font-weight: 600; margin: 3px 0; }
.proj-card .proj-rec  {
    color: var(--stark-good);
    font-size: 0.92rem;
    font-weight: 800;
    letter-spacing: 0.05em;
    margin-top: 8px;
    padding-top: 6px;
    border-top: 1px dashed var(--stark-border);
}
.proj-card .proj-rec.none { color: var(--stark-text-dim); }
.proj-card .proj-edge-pos { color: var(--stark-good); font-weight: 700; }
.proj-card .proj-edge-neg { color: var(--stark-bad); font-weight: 700; }
.proj-card .proj-edge-flat { color: var(--stark-text-dim); font-weight: 600; }

/* Lock picks */
.lock-picks-wrap {
    background: rgba(10, 14, 24, 0.7);
    border: 1px solid var(--stark-border);
    border-left: 3px solid var(--stark-good);
    border-radius: 4px;
    padding: 10px 14px;
    margin: 8px 0 4px 0;
    font-family: 'Courier New', monospace;
}
.lock-picks-title {
    color: var(--stark-good);
    font-weight: 800;
    font-size: 0.78rem;
    letter-spacing: 0.22em;
    text-transform: uppercase;
    margin-bottom: 6px;
}
.lock-pick {
    border-top: 1px dashed rgba(46, 204, 113, 0.25);
    padding: 6px 0 4px 0;
}
.lock-pick:first-of-type { border-top: none; padding-top: 2px; }
.lock-pick-head {
    display: flex;
    justify-content: space-between;
    align-items: baseline;
}
.lock-pick-desc {
    color: var(--stark-text);
    font-weight: 800;
    font-size: 0.92rem;
}
.lock-pick-prob {
    color: var(--stark-good);
    font-weight: 800;
    font-size: 1.0rem;
    text-shadow: 0 0 6px rgba(46, 204, 113, 0.4);
}
.lock-pick-meta {
    color: var(--stark-text-dim);
    font-weight: 600;
    font-size: 0.72rem;
    margin-top: 1px;
}
.lock-pick-rationale {
    color: var(--stark-gold);
    font-weight: 700;
    font-size: 0.78rem;
    margin-top: 3px;
}

/* Parlay booster */
.parlay-wrap {
    background: linear-gradient(135deg, rgba(252, 196, 25, 0.06) 0%, rgba(10, 14, 24, 0.7) 100%);
    border: 1px solid rgba(252, 196, 25, 0.35);
    border-left: 3px solid var(--stark-gold);
    border-radius: 4px;
    padding: 10px 14px;
    margin: 4px 0 12px 0;
    font-family: 'Courier New', monospace;
}
.parlay-title {
    color: var(--stark-gold);
    font-weight: 800;
    font-size: 0.78rem;
    letter-spacing: 0.22em;
    text-transform: uppercase;
    margin-bottom: 6px;
}
.parlay-leg {
    color: var(--stark-text);
    font-weight: 700;
    font-size: 0.85rem;
    margin: 2px 0;
}
.parlay-leg-prob {
    color: var(--stark-text-dim);
    font-weight: 600;
    font-size: 0.78rem;
}
.parlay-meta {
    color: var(--stark-text);
    font-weight: 600;
    font-size: 0.8rem;
    margin-top: 6px;
    padding-top: 6px;
    border-top: 1px dashed rgba(252, 196, 25, 0.25);
}
.parlay-leg-reason {
    color: var(--stark-text-dim);
    font-weight: 600;
    font-size: 0.74rem;
    margin: 1px 0 6px 14px;
}
.parlay-sub {
    color: var(--stark-text-dim);
    font-weight: 600;
    font-size: 0.74rem;
    margin-bottom: 8px;
}
.parlay-warn {
    color: var(--stark-text-dim);
    font-style: italic;
    font-weight: 600;
    font-size: 0.72rem;
    margin-top: 6px;
}

/* JP Mulligan's Safety Chips (right column) */
.chips-wrap {
    background: linear-gradient(135deg, rgba(0, 212, 255, 0.06) 0%, rgba(10, 14, 24, 0.7) 100%);
    border: 1px solid rgba(0, 212, 255, 0.35);
    border-left: 3px solid var(--stark-cyan);
    border-radius: 4px;
    padding: 10px 14px;
    margin: 4px 0 12px 0;
    font-family: 'Courier New', monospace;
    height: 100%;
}
.chips-title {
    color: var(--stark-cyan);
    font-weight: 800;
    font-size: 0.78rem;
    letter-spacing: 0.22em;
    text-transform: uppercase;
    margin-bottom: 6px;
    text-shadow: 0 0 8px var(--stark-cyan-glow);
}
.chips-sub {
    color: var(--stark-text-dim);
    font-weight: 600;
    font-size: 0.74rem;
    margin-bottom: 8px;
}
.chips-leg {
    color: var(--stark-text);
    font-weight: 700;
    font-size: 0.85rem;
    margin: 2px 0;
}
.chips-leg-meta {
    color: var(--stark-text-dim);
    font-weight: 600;
    font-size: 0.74rem;
}
.chips-leg-reason {
    color: var(--stark-text-dim);
    font-weight: 600;
    font-size: 0.74rem;
    margin: 1px 0 6px 14px;
}
.chips-meta {
    color: var(--stark-text);
    font-weight: 700;
    font-size: 0.85rem;
    margin-top: 6px;
    padding-top: 6px;
    border-top: 1px dashed rgba(0, 212, 255, 0.25);
}
.chips-warn {
    color: var(--stark-text-dim);
    font-style: italic;
    font-weight: 600;
    font-size: 0.72rem;
    margin-top: 6px;
}
.chips-parlay {
    border-top: 1px dashed rgba(0, 212, 255, 0.25);
    padding: 8px 0 6px 0;
}
.chips-parlay:first-of-type { border-top: none; padding-top: 2px; }
.chips-parlay-head {
    color: var(--stark-text);
    font-weight: 700;
    font-size: 0.85rem;
    margin-bottom: 4px;
    letter-spacing: 0.05em;
}
.chips-leg-game {
    color: var(--stark-text-dim);
    font-weight: 600;
    font-size: 0.74rem;
}
.chips-payout {
    color: var(--stark-good);
    font-weight: 800;
    font-size: 0.9rem;
    text-shadow: 0 0 6px rgba(46, 204, 113, 0.35);
}

/* Payout pill for Jamie's & HR */
.parlay-payout {
    color: var(--stark-good);
    font-weight: 800;
    text-shadow: 0 0 6px rgba(46, 204, 113, 0.35);
}

/* Lock-picks banner (OVERVIEW + P&L) */
.lock-banner {
    background: linear-gradient(135deg, rgba(252, 196, 25, 0.10) 0%, rgba(10, 14, 24, 0.85) 100%);
    border: 1px solid rgba(252, 196, 25, 0.55);
    border-left: 4px solid var(--stark-gold);
    border-radius: 6px;
    padding: 14px 18px;
    margin-bottom: 18px;
    font-family: 'Courier New', monospace;
}
.lock-banner-title {
    color: var(--stark-gold);
    font-weight: 900;
    font-size: 0.95rem;
    letter-spacing: 0.22em;
    text-transform: uppercase;
    text-shadow: 0 0 10px rgba(252, 196, 25, 0.45);
}
.lock-banner-sub {
    color: var(--stark-text-dim);
    font-weight: 600;
    font-size: 0.78rem;
    margin: 4px 0 10px 0;
}
.lock-banner-empty {
    color: var(--stark-text-dim);
    font-weight: 600;
    font-size: 0.85rem;
    margin-top: 6px;
}
.lock-row {
    display: flex;
    align-items: flex-start;
    gap: 12px;
    padding: 8px 0;
    border-top: 1px dashed rgba(252, 196, 25, 0.25);
}
.lock-row:first-of-type { border-top: none; padding-top: 4px; }
.lock-row-num {
    color: var(--stark-gold);
    font-weight: 900;
    font-size: 1.4rem;
    min-width: 28px;
    line-height: 1.1;
}
.lock-row-body { flex: 1; }
.lock-row-desc {
    color: var(--stark-text);
    font-weight: 800;
    font-size: 1.0rem;
    margin-bottom: 2px;
}
.lock-row-meta {
    color: var(--stark-text);
    font-weight: 700;
    font-size: 0.82rem;
}
.lock-row-rationale {
    color: var(--stark-text-dim);
    font-weight: 600;
    font-size: 0.76rem;
    margin-top: 2px;
}

/* HR parlay banner */
.hr-parlay-wrap {
    background: linear-gradient(135deg, rgba(255, 59, 48, 0.10) 0%, rgba(10, 14, 24, 0.85) 100%);
    border: 1px solid rgba(255, 59, 48, 0.45);
    border-left: 4px solid var(--stark-bad);
    border-radius: 6px;
    padding: 14px 18px;
    margin-bottom: 18px;
    font-family: 'Courier New', monospace;
}
.hr-parlay-title {
    color: #ff7a73;
    font-weight: 900;
    font-size: 0.95rem;
    letter-spacing: 0.22em;
    text-transform: uppercase;
    text-shadow: 0 0 10px rgba(255, 59, 48, 0.4);
}
.hr-parlay-sub {
    color: var(--stark-text-dim);
    font-weight: 600;
    font-size: 0.78rem;
    margin: 4px 0 10px 0;
}
.hr-leg {
    border-top: 1px dashed rgba(255, 59, 48, 0.25);
    padding: 6px 0 4px 0;
}
.hr-leg:first-of-type { border-top: none; padding-top: 2px; }
.hr-leg-head { display: flex; justify-content: space-between; align-items: baseline; }
.hr-leg-game { color: var(--stark-text-dim); font-weight: 600; font-size: 0.72rem; }
.hr-leg-prob { color: #ff7a73; font-weight: 800; font-size: 1.0rem; }
.hr-leg-meta { color: var(--stark-text-dim); font-weight: 600; font-size: 0.72rem; }
.hr-leg-conf { color: var(--stark-gold); font-weight: 700; font-size: 0.78rem; margin-top: 2px; }
.hr-parlay-meta {
    color: var(--stark-text);
    font-weight: 700;
    font-size: 0.85rem;
    margin-top: 8px;
    padding-top: 6px;
    border-top: 1px dashed rgba(255, 59, 48, 0.25);
}

/* English factor breakdown */
.factor-english {
    background: rgba(15, 20, 32, 0.4);
    border: 1px solid var(--stark-border);
    border-radius: 4px;
    padding: 10px 14px;
    font-family: 'Courier New', monospace;
    color: var(--stark-text);
    font-weight: 600;
    font-size: 0.85rem;
}
.factor-english .factor-line {
    padding: 4px 0;
    line-height: 1.4;
}
.factor-english .factor-conclude {
    color: var(--stark-cyan);
    font-weight: 800;
    margin-top: 6px;
    padding-top: 6px;
    border-top: 1px dashed var(--stark-border);
    font-size: 0.9rem;
}

/* Input controls */
.stDateInput input, .stSelectbox div[data-baseweb="select"] > div {
    background-color: var(--stark-card) !important;
    border: 1px solid var(--stark-border) !important;
    color: var(--stark-text) !important;
    font-family: 'Courier New', monospace !important;
    font-weight: 600;
}

footer { visibility: hidden; }
</style>
"""
st.markdown(STARK_CSS, unsafe_allow_html=True)


NOTES_FILE = "notes.md"


@st.cache_data(ttl=900, show_spinner=False)
def cached_slate(target: date, enable_savant: bool, enable_fangraphs: bool,
                  enable_odds: bool, enable_weather: bool, enable_rotowire: bool,
                  enable_umpscorecards: bool, enable_statmuse_xcheck: bool,
                  enable_batters: bool, enable_bvp: bool):
    opts = SlateOptions(
        target=target,
        enable_savant=enable_savant,
        enable_fangraphs=enable_fangraphs,
        enable_odds=enable_odds,
        enable_weather=enable_weather,
        enable_rotowire=enable_rotowire,
        enable_umpscorecards=enable_umpscorecards,
        enable_statmuse_xcheck=enable_statmuse_xcheck,
        enable_batters=enable_batters,
        enable_bvp=enable_bvp,
    )
    return build_slate(opts)


def _load_notes() -> str:
    try:
        with open(NOTES_FILE, "r", encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def _save_notes(text: str) -> None:
    with open(NOTES_FILE, "w", encoding="utf-8") as f:
        f.write(text)


# ---------- formatters ----------

def d(v: Any, ndigits: int | None = None, suffix: str = "") -> str:
    if v is None or v == "":
        return DASH
    if v == "TBD":
        return "TBD"
    if isinstance(v, float):
        if math.isnan(v) or math.isinf(v):
            return DASH
        if ndigits is not None:
            return f"{v:.{ndigits}f}{suffix}"
    return f"{v}{suffix}"


def dn(v: Any) -> str:
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return DASH
    return str(v)


def fmt_ml(v: Any) -> str:
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return DASH
    try:
        n = int(round(float(v)))
        return f"+{n}" if n > 0 else str(n)
    except (TypeError, ValueError):
        return DASH


def fmt_pct(v: Any, ndigits: int = 1) -> str:
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return DASH
    try:
        return f"{float(v) * 100:.{ndigits}f}%"
    except (TypeError, ValueError):
        return DASH


def fmt_edge(v: Any) -> str:
    """Edge in %, signed."""
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return DASH
    try:
        pct = float(v) * 100
        return f"{pct:+.1f}%"
    except (TypeError, ValueError):
        return DASH


def edge_class(v: Any) -> str:
    if v is None:
        return "proj-edge-flat"
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "proj-edge-flat"
    if f >= 0.03:
        return "proj-edge-pos"
    if f <= -0.03:
        return "proj-edge-neg"
    return "proj-edge-flat"


# ---------- main ----------

def main() -> None:
    st.title("That's Baseball - 93.1")
    st.caption("Tuck your chin fella.. you don't wanna end up chin over shin")

    # Initialize source/hitter toggles in session_state (defaults all True).
    # Actual checkboxes live in the SETTINGS tab; this just primes the values.
    for key, default in (
        ("enable_savant", True),
        ("enable_fangraphs", True),
        ("enable_odds", True),
        ("enable_weather", True),
        ("enable_rotowire", True),
        ("enable_umpscorecards", True),
        ("enable_statmuse_xcheck", True),
        ("enable_batters", True),
        ("enable_bvp", True),
    ):
        if key not in st.session_state:
            st.session_state[key] = default

    enable_savant = st.session_state.enable_savant
    enable_fangraphs = st.session_state.enable_fangraphs
    enable_odds = st.session_state.enable_odds
    enable_weather = st.session_state.enable_weather
    enable_rotowire = st.session_state.enable_rotowire
    enable_umpscorecards = st.session_state.enable_umpscorecards
    enable_statmuse_xcheck = st.session_state.enable_statmuse_xcheck
    enable_batters = st.session_state.enable_batters
    enable_bvp = st.session_state.enable_bvp

    # Sidebar — Notes only now (source/hitter toggles moved to SETTINGS tab)
    with st.sidebar:
        st.header("Notes")
        existing_notes = _load_notes()
        notes_text = st.text_area(
            "Scratchpad — saved to notes.md",
            value=existing_notes,
            height=400,
            label_visibility="visible",
            key="notes_textarea",
        )
        nc1, nc2 = st.columns([1, 1])
        with nc1:
            if st.button("Save", use_container_width=True, key="save_notes_btn"):
                _save_notes(notes_text)
                st.toast("Notes saved.")
        with nc2:
            if st.button("Reload", use_container_width=True, key="reload_notes_btn"):
                st.rerun()

    c_date, c_btn = st.columns([4, 1])
    with c_date:
        target = st.date_input("Slate date (ET)", value=mlb.eastern_today())
    with c_btn:
        st.markdown("<div style='height: 1.85rem'></div>", unsafe_allow_html=True)
        if st.button("Refresh", use_container_width=True):
            cached_slate.clear()
            savant.clear_cache()
            fg.clear_cache()
            st.rerun()

    # Auto-settle pending P&L picks from past dates once per session.
    if "pnl_autosettle_done" not in st.session_state:
        try:
            pnl_log = pnl.auto_settle_pending()
            if pnl_log:
                st.session_state.pnl_settlement_log = pnl_log
        except Exception as exc:
            st.session_state.pnl_settlement_log = [f"auto_settle | {exc}"]
        st.session_state.pnl_autosettle_done = True

    with st.spinner("Querying data feeds..."):
        try:
            records, log, slate_meta = cached_slate(
                target, enable_savant, enable_fangraphs, enable_odds,
                enable_weather, enable_rotowire, enable_umpscorecards,
                enable_statmuse_xcheck, enable_batters, enable_bvp,
            )
        except Exception as exc:
            st.error(f"Couldn't fetch slate: {exc}")
            st.stop()

    if not records:
        st.info("No games scheduled for this date.")
        st.stop()

    probable_count = sum(
        1 for r in records for k in ("away_pitcher_name", "home_pitcher_name")
        if r.get(k) and r[k] != "TBD"
    )
    confirmed_lineups = sum(1 for r in records if r.get("lineup_status") == "Confirmed")
    has_odds = sum(1 for r in records if r.get("moneyline_home") is not None)
    has_edges = sum(
        1 for r in records
        if (r.get("edge_ml_home_pct") or 0) >= 0.03
        or (r.get("edge_ml_away_pct") or 0) >= 0.03
        or (r.get("edge_total_over_pct") or 0) >= 0.03
        or (r.get("edge_total_under_pct") or 0) >= 0.03
    )

    m1, m2, m3, m4, m5, m6 = st.columns(6)
    m1.metric("Games", len(records))
    m2.metric("Probables", f"{probable_count}/{len(records) * 2}")
    m3.metric("Confirmed", f"{confirmed_lineups}/{len(records)}")
    m4.metric("With Odds", f"{has_odds}/{len(records)}")
    m5.metric("Value Edges", f"{has_edges}/{len(records)}")
    m6.metric("Source Notes", len(log))

    tabs = st.tabs(
        ["OVERVIEW", "PITCHERS", "HITTERS", "LINES", "PARLAYS", "P&L", "CONDITIONS", "SETTINGS"]
    )

    with tabs[0]: _render_overview(records, slate_meta)
    with tabs[1]: _render_pitchers(records)
    with tabs[2]: _render_hitters(records)
    with tabs[3]: _render_lines(records)
    with tabs[4]: _render_projections(records, slate_meta)
    with tabs[5]: _render_pnl(slate_meta, target)
    with tabs[6]: _render_conditions(records)
    with tabs[7]: _render_settings(log)

    st.divider()
    _render_downloads(records, target)


# ---------- OVERVIEW ----------

def _render_overview(records: list[dict], slate_meta: dict | None = None) -> None:
    # Lock picks banner at the very top of the home screen
    if slate_meta and slate_meta.get("lock_picks"):
        st.markdown(_lock_picks_banner_html(slate_meta["lock_picks"]), unsafe_allow_html=True)

    rows = []
    for r in records:
        rows.append({
            "Time": r.get("first_pitch_et") or DASH,
            "Away": r.get("away_team") or DASH,
            "Home": r.get("home_team") or DASH,
            "Venue": r.get("venue") or DASH,
            "Away SP": r.get("away_pitcher_name") or DASH,
            "Away ERA": d(r.get("away_pitcher_era"), 2),
            "Away xERA": d(r.get("away_pitcher_xera"), 2),
            "Home SP": r.get("home_pitcher_name") or DASH,
            "Home ERA": d(r.get("home_pitcher_era"), 2),
            "Home xERA": d(r.get("home_pitcher_xera"), 2),
            "ML A/H": f"{fmt_ml(r.get('moneyline_away'))} / {fmt_ml(r.get('moneyline_home'))}",
            "Total": d(r.get("total"), 1),
            "Pred Total": d(r.get("pred_total"), 1),
            "Recommendation": r.get("pred_recommendation") or DASH,
            "Lineup": r.get("lineup_status") or DASH,
        })
    st.subheader("Tonight's Slate")
    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

    st.subheader("Matchup Cards")
    for r in records:
        away, home = r.get("away_team", ""), r.get("home_team", "")
        first_pitch = r.get("first_pitch_et", "")
        header = f"{away}  @  {home}    ·    {first_pitch or DASH}    ·    {r.get('venue') or DASH}"
        with st.expander(header):
            c_a, c_h = st.columns(2)
            with c_a:
                _pitcher_card(r, "away", away)
            with c_h:
                _pitcher_card(r, "home", home)

            # BvP dropdown — opposing batters vs each pitcher
            with st.expander("OPPOSING BATTERS vs Each Starter", expanded=False):
                bvp_a, bvp_h = st.columns(2)
                with bvp_a:
                    st.markdown(f"<div class='team-label'>{home.upper()} vs {r.get('away_pitcher_name') or DASH}</div>", unsafe_allow_html=True)
                    _render_bvp_table(r.get("home_batters") or [], r.get("away_pitcher_name", ""))
                with bvp_h:
                    st.markdown(f"<div class='team-label'>{away.upper()} vs {r.get('home_pitcher_name') or DASH}</div>", unsafe_allow_html=True)
                    _render_bvp_table(r.get("away_batters") or [], r.get("home_pitcher_name", ""))


def _pitcher_card(r: dict, side: str, team_label: str) -> None:
    name = r.get(f"{side}_pitcher_name") or "TBD"
    age = r.get(f"{side}_pitcher_age")
    hand = r.get(f"{side}_pitcher_hand") or ""
    rec = r.get(f"{side}_pitcher_record")
    extras = []
    if hand: extras.append(f"{hand}HP")
    if age: extras.append(f"Age {age}")
    if rec: extras.append(rec)
    sub = "  ·  ".join(extras) if extras else DASH

    st.markdown(f"<div class='team-label'>{team_label.upper()}</div>", unsafe_allow_html=True)
    st.markdown(f"<div class='pitcher-name-large'>{name}</div>", unsafe_allow_html=True)
    st.markdown(f"<div class='pitcher-sub'>{sub}</div>", unsafe_allow_html=True)

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("ERA", d(r.get(f"{side}_pitcher_era"), 2))
    m2.metric("xERA", d(r.get(f"{side}_pitcher_xera"), 2))
    m3.metric("WHIP", d(r.get(f"{side}_pitcher_whip"), 2))
    m4.metric("K/BB", d(r.get(f"{side}_pitcher_k_bb"), 2))

    n1, n2, n3, n4 = st.columns(4)
    n1.metric("xFIP", d(r.get(f"{side}_pitcher_xfip"), 2))
    n2.metric("BB/9", d(r.get(f"{side}_pitcher_bb_per_9"), 1))
    n3.metric("HR/9", d(r.get(f"{side}_pitcher_hr_per_9"), 2))
    n4.metric("SIERA", d(r.get(f"{side}_pitcher_siera"), 2))

    # Full arsenal as a clean mini-table
    arsenal = r.get(f"{side}_pitcher_arsenal") or []
    if arsenal:
        rows_html = []
        for p in arsenal:
            t = p.get("type") or DASH
            u = p.get("usage_pct")
            v = p.get("velocity")
            w = p.get("whiff_pct")
            rv = p.get("run_value_per_100")
            rows_html.append(
                f"<tr><td>{t}</td>"
                f"<td>{d(u, 0, suffix='%') if u is not None else DASH}</td>"
                f"<td>{d(v, 1) if v is not None else DASH}</td>"
                f"<td>{d(w, 1, suffix='%') if w is not None else DASH}</td>"
                f"<td>{d(rv, 2) if rv is not None else DASH}</td></tr>"
            )
        st.markdown(
            "<table class='arsenal-table'>"
            "<thead><tr><th>Pitch</th><th>Usage</th><th>Velo</th><th>Whiff</th><th>RV/100</th></tr></thead>"
            f"<tbody>{''.join(rows_html)}</tbody></table>",
            unsafe_allow_html=True,
        )
    else:
        st.caption(f"Arsenal: {DASH}")


def _render_bvp_table(batters: list[dict], opposing_pitcher_name: str) -> None:
    """Inline BvP table inside the matchup card."""
    if not batters:
        st.caption(f"{DASH} no batters available")
        return
    rows = []
    for b in batters:
        ab = b.get("bvp_ab")
        if not ab or ab == 0:
            rows.append({
                "Batter": b.get("name") or DASH,
                "Pos": b.get("position") or DASH,
                "AB": DASH, "H": DASH, "AVG": DASH, "HR": DASH, "BB": DASH, "K": DASH,
            })
            continue
        rows.append({
            "Batter": b.get("name") or DASH,
            "Pos": b.get("position") or DASH,
            "AB": dn(ab),
            "H": dn(b.get("bvp_h")),
            "AVG": _avg_str(b.get("bvp_avg")),
            "HR": dn(b.get("bvp_hr")),
            "BB": dn(b.get("bvp_bb")),
            "K": dn(b.get("bvp_k")),
        })
    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)


# ---------- PITCHERS ----------

def _render_pitchers(records: list[dict]) -> None:
    st.subheader("Probable Starters — Full Stat Line")
    rows = []
    for r in records:
        for side in ("away", "home"):
            rows.append({
                "Game": f"{r.get('away_team')} @ {r.get('home_team')}",
                "Side": side.title(),
                "Pitcher": r.get(f"{side}_pitcher_name") or DASH,
                "Hand": r.get(f"{side}_pitcher_hand") or DASH,
                "Age": dn(r.get(f"{side}_pitcher_age")),
                "W-L": r.get(f"{side}_pitcher_record") or DASH,
                "IP": d(r.get(f"{side}_pitcher_ip"), 1),
                "ERA": d(r.get(f"{side}_pitcher_era"), 2),
                "xERA": d(r.get(f"{side}_pitcher_xera"), 2),
                "xFIP": d(r.get(f"{side}_pitcher_xfip"), 2),
                "SIERA": d(r.get(f"{side}_pitcher_siera"), 2),
                "WHIP": d(r.get(f"{side}_pitcher_whip"), 2),
                "K/BB": d(r.get(f"{side}_pitcher_k_bb"), 2),
                "K/9": d(r.get(f"{side}_pitcher_k_per_9"), 1),
                "BB/9": d(r.get(f"{side}_pitcher_bb_per_9"), 1),
                "HR/9": d(r.get(f"{side}_pitcher_hr_per_9"), 2),
                "BABIP": d(r.get(f"{side}_pitcher_babip"), 3),
                "GB%": d(r.get(f"{side}_pitcher_gb_pct"), 1),
                "vs L OPS": d(r.get(f"{side}_pitcher_vs_l_ops"), 3),
                "vs R OPS": d(r.get(f"{side}_pitcher_vs_r_ops"), 3),
                "Home ERA": d(r.get(f"{side}_pitcher_home_era"), 2),
                "Away ERA": d(r.get(f"{side}_pitcher_away_era"), 2),
                "Last 5 ERA": d(r.get(f"{side}_pitcher_last5_era"), 2),
                "xwOBA-A": d(r.get(f"{side}_pitcher_xwoba_against"), 3),
                "Arsenal": r.get(f"{side}_pitcher_arsenal_summary") or DASH,
            })
    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)


# ---------- HITTERS ----------

def _render_hitters(records: list[dict]) -> None:
    st.subheader("Lineups — Season · L/R Splits · BvP")
    st.caption(
        "Lineup shown is confirmed when posted; otherwise projected (RotoWire) "
        "or previous-game order. BvP compares each batter to tonight's opposing starter."
    )
    for r in records:
        away_team = r.get("away_team", "")
        home_team = r.get("home_team", "")
        first_pitch = r.get("first_pitch_et", "")
        status = r.get("lineup_status", "Pending")
        header = f"{away_team}  @  {home_team}    ·    {first_pitch or DASH}"
        with st.expander(header):
            st.markdown(_status_pill(status), unsafe_allow_html=True)
            c_a, c_h = st.columns(2)
            opposing_home = r.get("home_pitcher_name", "")
            opposing_away = r.get("away_pitcher_name", "")
            with c_a:
                st.markdown(f"<div class='team-label'>{away_team.upper()}  ·  vs {opposing_home or DASH}</div>", unsafe_allow_html=True)
                _render_lineup(r.get("away_batters", []), opposing_home)
            with c_h:
                st.markdown(f"<div class='team-label'>{home_team.upper()}  ·  vs {opposing_away or DASH}</div>", unsafe_allow_html=True)
                _render_lineup(r.get("home_batters", []), opposing_away)


def _render_lineup(batters: list[dict], opposing_pitcher: str) -> None:
    if not batters:
        st.markdown(f"<div style='color: var(--stark-text-dim); font-family: monospace;'>{DASH} no lineup available</div>", unsafe_allow_html=True)
        return
    for i, b in enumerate(batters, 1):
        name = b.get("name", DASH)
        pos = b.get("position", "")
        bat_side = b.get("bat_side", "")
        side_tag = f" ({bat_side}HB)" if bat_side else ""
        cls = ""
        bvp_ab = b.get("bvp_ab")
        bvp_avg = b.get("bvp_avg")
        if bvp_ab and bvp_ab >= 6 and bvp_avg is not None:
            if bvp_avg >= 0.350: cls = "hot"
            elif bvp_avg <= 0.150: cls = "cold"

        season_line = (
            f"{_avg_str(b.get('avg'))} / {_avg_str(b.get('obp'))} / {_avg_str(b.get('slg'))}"
            f"  ·  OPS {_avg_str(b.get('ops'))}"
            f"  ·  HR {dn(b.get('hr'))}"
            f"  ·  RBI {dn(b.get('rbi'))}"
        )
        split_line = (
            f"vs LHP {_avg_str(b.get('vs_l_avg'))} (PA {dn(b.get('vs_l_pa'))})"
            f"  ·  vs RHP {_avg_str(b.get('vs_r_avg'))} (PA {dn(b.get('vs_r_pa'))})"
        )
        arsenal_ba = b.get("vs_arsenal_ba")
        arsenal_slg = b.get("vs_arsenal_slg")
        arsenal_cov = b.get("vs_arsenal_coverage_pct")
        if arsenal_ba is not None:
            arsenal_line = (
                f"vs {opposing_pitcher or DASH}'s arsenal: "
                f"AVG {_avg_str(arsenal_ba)}"
                + (f"  ·  SLG {_avg_str(arsenal_slg)}" if arsenal_slg is not None else "")
                + (f"  ·  ({arsenal_cov:.0f}% of mix covered)" if arsenal_cov else "")
            )
        else:
            arsenal_line = f"vs {opposing_pitcher or DASH}'s arsenal: {DASH}"
        if bvp_ab and bvp_ab > 0:
            bvp_line = (
                f"vs {opposing_pitcher or DASH}:  {dn(b.get('bvp_h'))}-for-{dn(bvp_ab)}"
                f"  ·  AVG {_avg_str(bvp_avg)}"
                f"  ·  HR {dn(b.get('bvp_hr'))}"
                f"  ·  K {dn(b.get('bvp_k'))}"
            )
        else:
            bvp_line = f"vs {opposing_pitcher or DASH}:  no prior PA"

        html = (
            f'<div class="hitter-row {cls}">'
            f'<span style="color: var(--stark-text-dim);">{i}.</span> '
            f'<span class="hitter-name">{name}</span>'
            f'<span class="hitter-pos">{pos}{side_tag}</span>'
            f'<div class="hitter-stats">{season_line}</div>'
            f'<div class="hitter-split">{split_line}</div>'
            f'<div class="hitter-arsenal">{arsenal_line}</div>'
            f'<div class="hitter-bvp">{bvp_line}</div>'
            f'</div>'
        )
        st.markdown(html, unsafe_allow_html=True)


# ---------- LINES ----------

def _render_lines(records: list[dict]) -> None:
    st.subheader("Betting Lines — Opening vs Current")
    st.caption(
        "Opening = first odds we observed today. Current = most recent. "
        "Median across the books that responded."
    )
    rows = []
    for r in records:
        rows.append({
            "Game": f"{r.get('away_team')} @ {r.get('home_team')}",
            "Time": r.get("first_pitch_et") or DASH,
            "Open ML (A)": fmt_ml(r.get("open_moneyline_away")),
            "Open ML (H)": fmt_ml(r.get("open_moneyline_home")),
            "Curr ML (A)": fmt_ml(r.get("moneyline_away")),
            "Curr ML (H)": fmt_ml(r.get("moneyline_home")),
            "Open RL (A)": _rl_str(r.get("open_run_line_away_pts"), r.get("open_run_line_away_price")),
            "Open RL (H)": _rl_str(r.get("open_run_line_home_pts"), r.get("open_run_line_home_price")),
            "Curr RL (A)": _rl_str(r.get("run_line_away_pts"), r.get("run_line_away_price")),
            "Curr RL (H)": _rl_str(r.get("run_line_home_pts"), r.get("run_line_home_price")),
            "Open Total": _total_str(r.get("open_total"), r.get("open_total_over_price"), r.get("open_total_under_price")),
            "Curr Total": _total_str(r.get("total"), r.get("total_over_price"), r.get("total_under_price")),
            "Books": dn(r.get("book_count")),
        })
    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

    st.subheader("Notable Line Movement")
    moved = []
    for r in records:
        oml_h = r.get("open_moneyline_home")
        cml_h = r.get("moneyline_home")
        ot = r.get("open_total")
        ct = r.get("total")
        ml_delta = int(round(cml_h - oml_h)) if (oml_h is not None and cml_h is not None) else None
        total_delta = round(ct - ot, 1) if (ot is not None and ct is not None) else None
        if (ml_delta is not None and abs(ml_delta) >= 10) or (total_delta is not None and abs(total_delta) >= 0.5):
            moved.append({"game": f"{r.get('away_team')} @ {r.get('home_team')}",
                          "ml_delta": ml_delta, "total_delta": total_delta})
    if not moved:
        st.caption(f"{DASH} No significant movement yet (or only one snapshot captured today).")
    else:
        for m in moved:
            cols = st.columns([3, 1, 1])
            cols[0].markdown(f"<div style='font-family: monospace; padding-top: 8px; font-weight: 600;'>{m['game']}</div>", unsafe_allow_html=True)
            cols[1].metric("Home ML Move", value=DASH if m["ml_delta"] is None else f"{m['ml_delta']:+d}")
            cols[2].metric("Total Move", value=DASH if m["total_delta"] is None else f"{m['total_delta']:+.1f}")


# ---------- PROJECTIONS ----------

def _render_projections(records: list[dict], slate_meta: dict | None = None) -> None:
    st.subheader("Run-Expectancy Model Projections")
    st.caption(
        "Model: league-baseline scoring scaled by team wRC+, opposing pitcher xERA "
        "(IP-weighted, regressed to mean for small samples), park run/HR factor, "
        "temperature, umpire favor, and a small home-field constant. Win % from a "
        "normal CDF on projected run differential. Edge = our probability minus the "
        "median sportsbook's implied probability (juice removed). Anything ≥ +3% is "
        "flagged green; pick the markets you trust most."
    )

    # SLATE-LEVEL: Home-run parlay of the day
    if slate_meta and slate_meta.get("home_run_parlay"):
        st.markdown(_hr_parlay_html(slate_meta["home_run_parlay"]), unsafe_allow_html=True)

    # SLATE-LEVEL: JP Mulligan's Safety Chips (always renders — shows "stale cache, refresh" if data missing)
    jp = (slate_meta or {}).get("jp_mulligan")
    if jp is None:
        st.markdown(
            "<div class='chips-wrap'>"
            "<div class='chips-title'>JP MULLIGAN'S SAFETY CHIPS — SLATE-WIDE</div>"
            "<div class='chips-meta'>Slate metadata missing — likely a stale cache. "
            "Click <b>Refresh</b> in the top right to rebuild.</div>"
            "</div>",
            unsafe_allow_html=True,
        )
    else:
        st.markdown(_jp_mulligan_slate_html(jp), unsafe_allow_html=True)

    # Sort by best edge so the most actionable games surface first
    def best_edge(r):
        edges = [
            r.get("edge_ml_home_pct"), r.get("edge_ml_away_pct"),
            r.get("edge_total_over_pct"), r.get("edge_total_under_pct"),
            r.get("edge_run_line_home_pct"), r.get("edge_run_line_away_pct"),
        ]
        edges = [e for e in edges if e is not None]
        return max(edges) if edges else -1

    sorted_records = sorted(records, key=best_edge, reverse=True)

    summary_rows = []
    for r in sorted_records:
        summary_rows.append({
            "Game": f"{r.get('away_team')} @ {r.get('home_team')}",
            "Pred A": d(r.get("pred_runs_away"), 2),
            "Pred H": d(r.get("pred_runs_home"), 2),
            "Pred Tot": d(r.get("pred_total"), 2),
            "Vegas Tot": d(r.get("total"), 1),
            "Win% A": fmt_pct(r.get("pred_away_win_pct")),
            "Win% H": fmt_pct(r.get("pred_home_win_pct")),
            "ML A Edge": fmt_edge(r.get("edge_ml_away_pct")),
            "ML H Edge": fmt_edge(r.get("edge_ml_home_pct")),
            "Over Edge": fmt_edge(r.get("edge_total_over_pct")),
            "Under Edge": fmt_edge(r.get("edge_total_under_pct")),
            "Recommendation": r.get("pred_recommendation") or DASH,
        })
    st.dataframe(pd.DataFrame(summary_rows), use_container_width=True, hide_index=True)

    st.subheader("Per-Game Detail")
    for r in sorted_records:
        away = r.get("away_team", "")
        home = r.get("home_team", "")
        rec_text = r.get("pred_recommendation") or "—"
        rec_class = "bet-good" if rec_text != "—" else "bet-bad"
        rec_html_class = "" if rec_text == "—" else "none"

        # Pretty-printed prediction summary
        runs_a = r.get("pred_runs_away")
        runs_h = r.get("pred_runs_home")
        tot = r.get("pred_total")
        vegas_tot = r.get("total")
        wp_a = r.get("pred_away_win_pct")
        wp_h = r.get("pred_home_win_pct")
        ml_a_imp = r.get("pred_implied_ml_away")
        ml_h_imp = r.get("pred_implied_ml_home")

        proj_html = (
            f"<div class='proj-card {rec_class}'>"
            f"<div class='proj-game'>{away}  @  {home}</div>"
            f"<div class='proj-line'>Predicted score: <b>{d(runs_a, 2)}</b> — <b>{d(runs_h, 2)}</b>"
            f"   ·   Total: <b>{d(tot, 2)}</b>"
            + (f" (Vegas {d(vegas_tot, 1)})" if vegas_tot is not None else "")
            + "</div>"
            f"<div class='proj-line'>Win %: Away <b>{fmt_pct(wp_a)}</b> "
            f"({fmt_ml(ml_a_imp)})  ·  Home <b>{fmt_pct(wp_h)}</b> ({fmt_ml(ml_h_imp)})"
            "</div>"
            f"<div class='proj-line'>Edges vs Vegas:  "
            f"<span class='{edge_class(r.get('edge_ml_away_pct'))}'>Away ML {fmt_edge(r.get('edge_ml_away_pct'))}</span> · "
            f"<span class='{edge_class(r.get('edge_ml_home_pct'))}'>Home ML {fmt_edge(r.get('edge_ml_home_pct'))}</span> · "
            f"<span class='{edge_class(r.get('edge_total_over_pct'))}'>Over {fmt_edge(r.get('edge_total_over_pct'))}</span> · "
            f"<span class='{edge_class(r.get('edge_total_under_pct'))}'>Under {fmt_edge(r.get('edge_total_under_pct'))}</span> · "
            f"<span class='{edge_class(r.get('edge_run_line_home_pct'))}'>H -1.5 {fmt_edge(r.get('edge_run_line_home_pct'))}</span> · "
            f"<span class='{edge_class(r.get('edge_run_line_away_pct'))}'>A +1.5 {fmt_edge(r.get('edge_run_line_away_pct'))}</span>"
            "</div>"
            f"<div class='proj-rec {rec_html_class}'>Recommendation: {rec_text}</div>"
            "</div>"
        )
        st.markdown(proj_html, unsafe_allow_html=True)

        # Do-or-Die picks (full-width)
        picks = r.get("prop_picks") or []
        if picks:
            st.markdown(_lock_picks_html(picks), unsafe_allow_html=True)

        # Jamie's Finger Banging Plays (full-width per game)
        jamies = r.get("jamies_play") or {}
        has_odds = r.get("moneyline_home") is not None
        if jamies and jamies.get("legs"):
            st.markdown(_jamies_play_html(jamies), unsafe_allow_html=True)
        else:
            st.markdown(
                "<div class='parlay-wrap'><div class='parlay-title'>JAMIE'S FINGER BANGING PLAYS OF THE GAME</div>"
                + ("<div class='parlay-meta'>No qualifying +100 to +400 parlay surfaced for this game.</div>" if has_odds else "<div class='parlay-meta'>No odds available.</div>")
                + "</div>",
                unsafe_allow_html=True,
            )

        # Factor breakdown (plain English)
        with st.expander(f"Factor breakdown — {away} @ {home}"):
            fa = r.get("pred_factors_away") or {}
            fh = r.get("pred_factors_home") or {}
            cols = st.columns(2)
            with cols[0]:
                st.markdown(f"<div class='team-label'>{away.upper()} EXPECTED RUNS</div>", unsafe_allow_html=True)
                st.markdown(_factors_english_html(fa, runs_a, away, r, "away"), unsafe_allow_html=True)
            with cols[1]:
                st.markdown(f"<div class='team-label'>{home.upper()} EXPECTED RUNS</div>", unsafe_allow_html=True)
                st.markdown(_factors_english_html(fh, runs_h, home, r, "home"), unsafe_allow_html=True)


# ---------- CONDITIONS ----------

def _render_conditions(records: list[dict]) -> None:
    st.subheader("Conditions — Weather · Park · Umpire")
    rows = []
    for r in records:
        rows.append({
            "Game": f"{r.get('away_team')} @ {r.get('home_team')}",
            "Time": r.get("first_pitch_et") or DASH,
            "Venue": r.get("venue") or DASH,
            "Roof": (r.get("roof") or DASH).title() if r.get("roof") else DASH,
            "Temp °F": dn(r.get("temp_f")),
            "Feels °F": dn(r.get("feels_like_f")),
            "Wind": _wind_str(r.get("wind_speed_mph"), r.get("wind_dir_cardinal"), r.get("wind_gust_mph")),
            "Humid %": dn(r.get("humidity_pct")),
            "Cloud %": dn(r.get("clouds_pct")),
            "Sky": r.get("condition") or DASH,
            "Rain Prob": _pct_str(r.get("pop")),
            "HP Umpire": r.get("hp_umpire") or DASH,
            "Ump Acc %": d(r.get("ump_accuracy_pct"), 1),
            "Ump Favor": d(r.get("ump_favor_runs"), 2),
            "HR Factor": d(r.get("pred_park_hr_factor"), 2),
        })
    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)


# ---------- LOGS ----------

def _lock_picks_banner_html(picks: list[dict]) -> str:
    """Compact banner for OVERVIEW (and reused on P&L tab)."""
    if not picks:
        return (
            "<div class='lock-banner'>"
            "<div class='lock-banner-title'>TONIGHT'S LOCK PICKS</div>"
            "<div class='lock-banner-empty'>No qualifying picks tonight at the 55.6% probability floor.</div>"
            "</div>"
        )
    rows = []
    for i, p in enumerate(picks, 1):
        prob = (p.get("probability") or 0) * 100
        fair = p.get("max_fair_price_american")
        payout = p.get("payout_on_10")
        rows.append(
            "<div class='lock-row'>"
            f"<div class='lock-row-num'>{i}</div>"
            "<div class='lock-row-body'>"
            f"<div class='lock-row-desc'>{p.get('description','')}</div>"
            f"<div class='lock-row-meta'>"
            f"Model <b>{prob:.0f}%</b>  ·  "
            f"Fair price <b>{fmt_ml(fair)}</b>  ·  "
            f"$10 → <b>{_payout_str(payout)}</b>"
            "</div>"
            f"<div class='lock-row-rationale'>{p.get('rationale','')}</div>"
            "</div>"
            "</div>"
        )
    return (
        "<div class='lock-banner'>"
        "<div class='lock-banner-title'>TONIGHT'S LOCK PICKS — DIE-IF-THEY-LOSE</div>"
        "<div class='lock-banner-sub'>Top picks across the slate at "
        "≥55.6% model probability (fair price -125 or shorter). "
        "Unit size: $10 (1% of bankroll).</div>"
        + "".join(rows)
        + "</div>"
    )


def _render_pnl(slate_meta: dict | None, target: date) -> None:
    st.subheader("P&L")
    stats = pnl.summary_stats()
    bk = stats.get("bankroll") or 1000.0
    bal = stats.get("balance") or bk
    profit = stats.get("total_profit") or 0.0
    wins = stats.get("wins", 0)
    losses = stats.get("losses", 0)
    pushes = stats.get("pushes", 0)
    hit_rate = stats.get("hit_rate")
    roi = stats.get("roi")
    streak = stats.get("streak", 0)
    streak_kind = stats.get("streak_kind", "")
    streak_str = f"{streak} {streak_kind.upper()}" if streak else "—"

    m1, m2, m3, m4, m5, m6 = st.columns(6)
    m1.metric("Bankroll", f"${bk:,.0f}")
    m2.metric("Balance", f"${bal:,.2f}", delta=f"${profit:+,.2f}")
    m3.metric("Record", f"{wins}-{losses}-{pushes}")
    m4.metric("Hit Rate", f"{hit_rate * 100:.1f}%" if hit_rate is not None else "—")
    m5.metric("ROI", f"{roi * 100:+.1f}%" if roi is not None else "—")
    m6.metric("Streak", streak_str)

    # Tonight's locks (re-uses the banner renderer)
    picks = (slate_meta or {}).get("lock_picks") or []
    st.markdown(_lock_picks_banner_html(picks), unsafe_allow_html=True)

    # Lock-in + Settle controls
    locked = pnl.is_locked(target)
    c1, c2, c3 = st.columns([2, 1, 1])
    with c1:
        if locked:
            st.success(f"Picks for {target.isoformat()} are locked in. "
                       f"Settlement runs automatically once games go final.")
        else:
            st.info(f"Picks for {target.isoformat()} are not yet locked. "
                    "Click Lock In to freeze the day's picks for tracking.")
    with c2:
        disabled = locked or not picks
        if st.button("Lock In Today's Picks",
                     use_container_width=True, disabled=disabled, key="lock_in_btn"):
            if pnl.save_locked_picks(target, picks):
                st.toast(f"Locked {len(picks)} pick(s) for {target.isoformat()}.")
                st.rerun()
            else:
                st.warning("Already locked for this date.")
    with c3:
        if st.button("Settle Now", use_container_width=True, key="settle_btn"):
            settled = pnl.auto_settle_pending()
            st.session_state.pnl_settlement_log = settled
            st.toast("Settlement run complete.")
            st.rerun()

    # Bankroll curve
    df = pnl.ledger_dataframe()
    st.subheader("Bankroll Curve")
    if df.empty:
        st.caption(f"{DASH} No settled picks yet. The curve appears after the first day's games are final.")
    else:
        chart_df = df[["balance"]].copy()
        chart_df.index = range(1, len(chart_df) + 1)
        chart_df.index.name = "Pick #"
        st.line_chart(chart_df, height=260)

    # Ledger table
    st.subheader("Pick Ledger")
    if df.empty:
        st.caption(f"{DASH} No picks settled yet.")
    else:
        show_cols = [
            "date", "type", "player", "description", "line",
            "probability", "price_american", "stake_usd",
            "outcome", "profit_usd", "cumulative_profit", "balance",
        ]
        show_cols = [c for c in show_cols if c in df.columns]
        st.dataframe(df[show_cols].iloc[::-1], use_container_width=True, hide_index=True)

    # Settlement notes (if any)
    if st.session_state.get("pnl_settlement_log"):
        with st.expander("Settlement log"):
            st.code("\n".join(st.session_state.pnl_settlement_log), language="text")


def _render_settings(log: list[str]) -> None:
    st.subheader("Settings")
    st.caption(
        "Toggle data sources here. Changes refresh the slate automatically. "
        "Disable anything that's slow or noisy on a given day."
    )

    with st.expander("Sources", expanded=True):
        st.checkbox("Baseball Savant", key="enable_savant")
        st.checkbox("FanGraphs (pybaseball)", key="enable_fangraphs")
        st.checkbox("Odds API", key="enable_odds")
        st.checkbox("OpenWeather", key="enable_weather")
        st.checkbox("RotoWire (lineups)", key="enable_rotowire")
        st.checkbox("UmpScorecards", key="enable_umpscorecards")
        st.checkbox("StatMuse cross-check", key="enable_statmuse_xcheck")

    with st.expander("Hitters", expanded=False):
        st.checkbox("Enrich batters", key="enable_batters")
        st.checkbox(
            "Pull head-to-head BvP",
            key="enable_bvp",
            help="Career batter-vs-pitcher splits. Adds ~30 sec on first load.",
        )

    st.divider()
    st.subheader(f"Source Notes ({len(log)})")
    if not log:
        st.success("All sources returned cleanly.")
        return
    st.code("\n".join(log), language="text")


# ---------- DOWNLOADS ----------

def _render_downloads(records: list[dict], target: date) -> None:
    cols = all_columns()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(cols)
    for r in records:
        w.writerow(["" if r.get(c) is None else r.get(c) for c in cols])

    json_str = json.dumps(records, indent=2, default=str)

    a, b = st.columns(2)
    with a:
        st.download_button(
            "Download CSV",
            data=buf.getvalue().encode("utf-8-sig"),
            file_name=f"mlb_tonight_{target.isoformat()}.csv",
            mime="text/csv",
            use_container_width=True,
        )
    with b:
        st.download_button(
            "Download JSON",
            data=json_str.encode("utf-8"),
            file_name=f"mlb_tonight_{target.isoformat()}.json",
            mime="application/json",
            use_container_width=True,
        )


# ---------- helpers ----------

def _avg_str(v) -> str:
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return DASH
    try:
        f = float(v)
    except (TypeError, ValueError):
        return DASH
    s = f"{f:.3f}"
    if s.startswith("0."): return s[1:]
    if s.startswith("-0."): return "-" + s[2:]
    return s


def _rl_str(pts, price) -> str:
    if pts is None and price is None: return DASH
    p = f"{float(pts):+.1f}" if pts is not None else DASH
    return f"{p} ({fmt_ml(price)})"


def _total_str(total, over_price, under_price) -> str:
    if total is None: return DASH
    return f"{float(total):.1f}  O{fmt_ml(over_price)}/U{fmt_ml(under_price)}"


def _wind_str(speed, cardinal, gust) -> str:
    if speed is None and not cardinal: return DASH
    parts = []
    if cardinal: parts.append(str(cardinal))
    if speed is not None: parts.append(f"{float(speed):.0f} mph")
    if gust is not None: parts.append(f"gust {float(gust):.0f}")
    return " ".join(parts) if parts else DASH


def _pct_str(v) -> str:
    if v is None: return DASH
    try: f = float(v)
    except (TypeError, ValueError): return DASH
    if 0 <= f <= 1: f *= 100
    return f"{f:.0f}%"


def _lock_picks_html(picks: list[dict]) -> str:
    """Render the 'do-or-die' lock picks for one game."""
    rows = []
    for p in picks:
        prob = p.get("probability") or 0.0
        max_price = p.get("max_fair_price_american")
        max_price_str = fmt_ml(max_price) if max_price is not None else DASH
        rows.append(
            f'<div class="lock-pick">'
            f'<div class="lock-pick-head">'
            f'<span class="lock-pick-desc">{p.get("description", "")}</span>'
            f'<span class="lock-pick-prob">{prob * 100:.0f}%</span>'
            f'</div>'
            f'<div class="lock-pick-meta">Fair price at most: {max_price_str}  ·  Type: {p.get("type", "")}</div>'
            f'<div class="lock-pick-rationale">{p.get("rationale", "")}</div>'
            f'</div>'
        )
    return (
        '<div class="lock-picks-wrap">'
        '<div class="lock-picks-title">DO-OR-DIE PICKS</div>'
        + "".join(rows)
        + '</div>'
    )


def _jamies_play_html(jamies: dict) -> str:
    """Render the analyst-style parlay block for one game ('Jamie's Plays')."""
    legs = jamies.get("legs", [])
    american = jamies.get("combined_book_american")
    american_str = fmt_ml(american) if american is not None else DASH
    model_p = jamies.get("combined_model_probability") or 0.0
    total_edge = jamies.get("total_edge") or 0.0
    min_t = jamies.get("min_payout_target_american", 100)
    max_t = jamies.get("max_payout_target_american", 400)
    payout = _ensure_payout(jamies, "combined_book_american")
    fallback = jamies.get("fallback_no_edge", False)
    leg_lines = []
    for leg in legs:
        leg_lines.append(
            '<div class="parlay-leg">· '
            f'<b>{leg.get("label", "")}</b> '
            f'<span class="parlay-leg-prob">({fmt_ml(leg.get("book_american"))} · '
            f'model {(leg.get("model_probability") or 0) * 100:.0f}% · '
            f'edge {(leg.get("edge") or 0) * 100:+.1f}%)</span>'
            '</div>'
            '<div class="parlay-leg-reason">' + (leg.get("rationale", "") or "") + '</div>'
        )
    meta_warn = ""
    if fallback:
        meta_warn = (
            '<div class="parlay-warn">No legs cleared the edge threshold; '
            'falling back to highest-probability combo within the target window.</div>'
        )
    return (
        '<div class="parlay-wrap">'
        '<div class="parlay-title">JAMIE\'S FINGER BANGING PLAYS OF THE GAME</div>'
        '<div class="parlay-sub">Target: combined parlay payout '
        f'<b>+{min_t}</b> to <b>+{max_t}</b> (combined, not per leg).</div>'
        + "".join(leg_lines)
        + f'<div class="parlay-meta">'
        f'<b>Combined book payout: {american_str}</b>  ·  '
        f'<span class="parlay-payout">$10 → {_payout_str(payout)}</span>  ·  '
        f'Model probability: <b>{model_p * 100:.0f}%</b>  ·  '
        f'Total edge: <b>{total_edge * 100:+.1f}%</b>'
        '</div>'
        + meta_warn
        + '</div>'
    )


def _payout_str(payout: float | None) -> str:
    if payout is None:
        return DASH
    try:
        return f"${float(payout):.2f}"
    except (TypeError, ValueError):
        return DASH


def _ensure_payout(parlay: dict, american_key: str = "combined_book_american") -> float | None:
    """Return the stored $10 payout; if missing (e.g., stale cached slate
    written before payout_on_10 was added), recompute from the American price."""
    p = parlay.get("payout_on_10")
    if p is not None:
        return p
    return payout_on_stake(parlay.get(american_key), 10.0)


def _jp_mulligan_slate_html(jp_mulligan: dict) -> str:
    """Slate-level safety chips: up to 5 cross-game parlays, combined >= -150."""
    parlays = jp_mulligan.get("parlays") or []
    min_target = jp_mulligan.get("min_payout_target_american", -150)
    max_target = jp_mulligan.get("max_parlays_target", 5)
    if not parlays:
        return (
            '<div class="chips-wrap">'
            '<div class="chips-title">JP MULLIGAN\'S SAFETY CHIPS — SLATE-WIDE</div>'
            f'<div class="chips-meta">No safe combos at -{abs(min_target)} or better surfaced across tonight\'s slate.</div>'
            '</div>'
        )
    body = []
    for i, p in enumerate(parlays, 1):
        american = p.get("combined_book_american")
        american_str = fmt_ml(american)
        model_p = p.get("combined_model_probability") or 0.0
        payout = _ensure_payout(p, "combined_book_american")
        legs_html = []
        for leg in p.get("legs", []):
            legs_html.append(
                '<div class="chips-leg">· '
                f'<b>{leg.get("label", "")}</b>  '
                f'<span class="chips-leg-game">[{leg.get("game_label", "")}]</span>  '
                f'<span class="chips-leg-meta">({fmt_ml(leg.get("book_american"))} · '
                f'model {(leg.get("model_probability") or 0) * 100:.0f}%)</span>'
                '</div>'
            )
        body.append(
            '<div class="chips-parlay">'
            f'<div class="chips-parlay-head">PARLAY {i}  ·  '
            f'<b>Combined {american_str}</b>  ·  '
            f'Probability <b>{model_p * 100:.0f}%</b>  ·  '
            f'<span class="chips-payout">$10 → {_payout_str(payout)}</span>'
            '</div>'
            + "".join(legs_html)
            + '</div>'
        )
    return (
        '<div class="chips-wrap">'
        '<div class="chips-title">JP MULLIGAN\'S SAFETY CHIPS — SLATE-WIDE</div>'
        f'<div class="chips-sub">Cross-game parlays, 2-3 legs each, combined price '
        f'<b>≥ -{abs(min_target)}</b>. No two legs from the same game. '
        f'Ranked by combined model probability. Up to <b>{max_target}</b> if multiple safe combos exist.</div>'
        + "".join(body)
        + '</div>'
    )


def _hr_parlay_html(hr_parlay: dict) -> str:
    """Slate-level home-run parlay banner."""
    legs = hr_parlay.get("legs") or []
    if not legs:
        return ""
    combined = hr_parlay.get("combined_probability") or 0.0
    american = hr_parlay.get("implied_american")
    american_str = fmt_ml(american) if american is not None else DASH
    payout = _ensure_payout(hr_parlay, "implied_american")
    rows = []
    for L in legs:
        confluences = " · ".join(L.get("confluences", [])) or "—"
        rows.append(
            '<div class="hr-leg">'
            f'<div class="hr-leg-head"><b>{L.get("player", "?")}</b>'
            f' <span class="hr-leg-game">({L.get("game", "")})</span>'
            f' <span class="hr-leg-prob">{(L.get("model_hr_probability") or 0) * 100:.0f}%</span></div>'
            f'<div class="hr-leg-meta">vs {L.get("opposing_pitcher", "?")}  ·  '
            f'season HR/PA {(L.get("hr_per_pa_season") or 0) * 100:.1f}%</div>'
            f'<div class="hr-leg-conf">{confluences}</div>'
            '</div>'
        )
    return (
        '<div class="hr-parlay-wrap">'
        '<div class="hr-parlay-title">HOME RUN PARLAY OF THE DAY</div>'
        '<div class="hr-parlay-sub">Picks driven by confluence of batter HR rate, pitcher HR/9, '
        'park HR factor, temperature, and arsenal SLG matchup.</div>'
        + "".join(rows)
        + f'<div class="hr-parlay-meta">Combined probability: <b>{combined * 100:.1f}%</b>  ·  '
        f'Implied price (fair): <b>{american_str}</b>  ·  '
        f'<span class="parlay-payout">$10 → {_payout_str(payout)}</span> at fair odds. '
        f'Books pay way more on HR parlays — check your sportsbook for the true ticket price.</div>'
        '</div>'
    )


# Factor categorization for English explanation
_FACTOR_LABEL = {
    "league_base": ("the MLB-average run rate", "neutral"),
    "home_wrc_plus": ("the lineup", "offense"),
    "away_wrc_plus": ("the lineup", "offense"),
    "home_pitching": ("the opposing pitching staff (starter + bullpen)", "pitching"),
    "away_pitching": ("the opposing pitching staff (starter + bullpen)", "pitching"),
    "park_run": ("the ballpark", "park"),
    "weather_temp": ("the weather", "weather"),
    "umpire": ("the home-plate umpire", "umpire"),
    "home_field_adv_runs": ("home-field advantage", "constant"),
}


def _factors_english_html(factors: dict, total_runs, team_name: str, record: dict, side: str) -> str:
    """Render a plain-English explanation of the run projection."""
    if not factors:
        return f"<div style='color: var(--stark-text-dim);'>{DASH}</div>"

    base = factors.get("league_base", 4.45)
    home_field = factors.get("home_field_adv_runs", 0.0)
    lines = [
        f"<div class='factor-line'>Every team starts at the MLB-average of "
        f"<b>{base:.2f}</b> runs per game.</div>"
    ]

    # Lineup quality
    wrc_key = "home_wrc_plus" if side == "home" else "away_wrc_plus"
    wrc = factors.get(wrc_key, 1.0)
    lines.append(_one_factor_english(
        f"<b>{team_name}'s lineup</b>",
        wrc,
        good_word="above average",
        bad_word="below average",
        big_threshold=0.06,
    ))

    # Opposing pitching
    pitch_key = "away_pitching" if side == "home" else "home_pitching"
    pitching = factors.get(pitch_key, 1.0)
    # Pitching multiplier > 1 means OPPONENT pitching is weak → boost expected runs
    lines.append(_one_factor_english(
        "<b>The other team's pitching</b>",
        pitching,
        good_word="weaker than average (good for hitters)",
        bad_word="tougher than average (bad for hitters)",
        big_threshold=0.06,
    ))

    # Park
    park = factors.get("park_run", 1.0)
    venue = record.get("venue") or "the park"
    lines.append(_one_factor_english(
        f"<b>{venue}</b>",
        park,
        good_word="a hitter-friendly ballpark",
        bad_word="a pitcher-friendly ballpark",
        big_threshold=0.04,
    ))

    # Weather
    weather = factors.get("weather_temp", 1.0)
    temp = record.get("temp_f")
    if temp is not None:
        if abs(weather - 1.0) < 0.005:
            lines.append(f"<div class='factor-line'>The {int(temp)}°F temperature is pretty neutral.</div>")
        else:
            verb = "helps" if weather > 1.0 else "hurts"
            pct = abs(weather - 1.0) * 100
            lines.append(
                f"<div class='factor-line'>The <b>{int(temp)}°F</b> air {verb} scoring by about <b>{pct:.0f}%</b> "
                f"({'warm air carries the ball' if weather > 1.0 else 'cold air kills carry'})."
                "</div>"
            )

    # Umpire
    ump = factors.get("umpire", 1.0)
    if abs(ump - 1.0) >= 0.005:
        verb = "helps hitters" if ump > 1.0 else "helps pitchers"
        pct = abs(ump - 1.0) * 100
        ump_name = record.get("hp_umpire", "tonight's umpire")
        lines.append(
            f"<div class='factor-line'><b>{ump_name}</b> behind the plate {verb} by about <b>{pct:.0f}%</b> "
            f"(based on his recent strike-zone tendencies)."
            "</div>"
        )

    # Home-field
    if side == "home":
        lines.append(
            f"<div class='factor-line'>Being the home team adds about "
            f"<b>{home_field:.2f}</b> runs (last-bat advantage)."
            "</div>"
        )
    elif home_field < 0:
        lines.append(
            f"<div class='factor-line'>Being on the road subtracts about "
            f"<b>{abs(home_field):.2f}</b> runs (no last at-bat)."
            "</div>"
        )

    # Conclusion
    if total_runs is not None:
        lines.append(
            f"<div class='factor-line factor-conclude'>Adding it all together, we project "
            f"<b>{team_name}</b> to score about <b>{total_runs:.2f}</b> runs."
            "</div>"
        )
    return '<div class="factor-english">' + "".join(lines) + '</div>'


def _one_factor_english(subject_html: str, multiplier: float,
                         good_word: str, bad_word: str,
                         big_threshold: float = 0.06) -> str:
    """One sentence describing how this factor moves the projection."""
    delta = multiplier - 1.0
    pct = abs(delta) * 100
    if abs(delta) < 0.01:
        return f"<div class='factor-line'>{subject_html} is essentially league-average tonight.</div>"
    descriptor = good_word if delta > 0 else bad_word
    magnitude = "much " if abs(delta) >= big_threshold else "a bit "
    direction = "boosts" if delta > 0 else "reduces"
    return (
        f"<div class='factor-line'>{subject_html} is {magnitude}{descriptor}, "
        f"which {direction} expected runs by about <b>{pct:.0f}%</b>."
        "</div>"
    )


def _status_pill(status: str) -> str:
    cls_map = {
        "Confirmed": "status-confirmed",
        "Projected (RotoWire)": "status-projected",
        "Previous game": "status-previous",
        "Pending": "status-pending",
    }
    cls = cls_map.get(status, "status-pending")
    return f'<span class="status-pill {cls}">{status}</span>'


if __name__ == "__main__":
    main()
