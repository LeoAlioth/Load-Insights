"""Snow on the panels: the cover model and the measured check.

The cover model follows pvlib ``snow.coverage_nrel`` (Marion et al. 2013):
an hour with at least ``SNOWFALL_THRESHOLD_CM`` of snowfall covers the array;
the cover slides off by ``SLIDING_COEFFICIENT * sin(tilt)`` per hour while
``temp_air > poa / SLIDE_M``; bare ground means bare panels.

Pure: no Home Assistant imports. Hour keys are local hour-start timestamps.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Dict, Optional, Sequence

SNOWFALL_THRESHOLD_CM = 1.0
DEPTH_THRESHOLD_M = 0.01
SLIDING_COEFFICIENT = 0.197  # pvlib default; learning it per site is a follow-up
SLIDE_M = -80.0  # W/m2/C, Marion's sliding condition


@dataclass(frozen=True)
class Weather:
    snowfall_cm: Dict[float, float]
    snow_depth_m: Dict[float, float]
    temp_c: Dict[float, float]
    poa_wm2: Dict[float, float]


def parse_open_meteo(payload: dict, tz) -> Weather:
    """Open-Meteo forecast API ``hourly`` block -> Weather keyed by local hour."""
    h = payload.get("hourly") or {}
    keys = [datetime.fromisoformat(t).replace(tzinfo=tz).timestamp() for t in h.get("time", [])]

    def col(name):
        vals = h.get(name) or []
        return {k: float(v) for k, v in zip(keys, vals) if v is not None}

    return Weather(
        snowfall_cm=col("snowfall"),
        snow_depth_m=col("snow_depth"),
        temp_c=col("temperature_2m"),
        poa_wm2=col("global_tilted_irradiance"),
    )


def cover_series(weather: Weather, tilt_deg: float, hours: Sequence[float],
                 start_cover: float = 0.0) -> Dict[float, float]:
    """Cover 0..1 per hour, walked in order from ``start_cover``."""
    slide = SLIDING_COEFFICIENT * math.sin(math.radians(tilt_deg))
    cover = start_cover
    out: Dict[float, float] = {}
    for h in hours:
        fall = weather.snowfall_cm.get(h)
        depth = weather.snow_depth_m.get(h)
        temp = weather.temp_c.get(h)
        poa = weather.poa_wm2.get(h)
        if fall is not None and fall >= SNOWFALL_THRESHOLD_CM:
            cover = 1.0
        elif depth is not None and depth < DEPTH_THRESHOLD_M:
            cover = 0.0
        elif temp is not None and poa is not None and temp > poa / SLIDE_M:
            cover = max(0.0, cover - slide)
        out[h] = cover
    return out
