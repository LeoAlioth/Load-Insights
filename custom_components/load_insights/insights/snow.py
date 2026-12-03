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
from typing import Dict, Optional, Sequence, Set, Tuple

SNOWFALL_THRESHOLD_CM = 1.0
DEPTH_THRESHOLD_M = 0.01
SLIDING_COEFFICIENT = 0.197  # pvlib default; learning it per site is a follow-up
SLIDE_M = -80.0  # W/m2/C, Marion's sliding condition
# Clearing feeds on itself: bare cells take in the sun, warm the panel and loosen the snow left on it
# from below. The bare share x grows logistically, logit(x) rising by GROWTH x (poa - SUN_FLOOR) per
# hour, never slower than Marion's slide (which opens the first gap). Fitted at Kozolec: 2 Dec, hand-
# cleaned to ~11 % bare, went 0.11 -> 0.65 -> ~1 bare at 650 / 722 W/m2 (-4 C); 28 Nov - 1 Dec
# (peaks 250-314 W/m2) stayed covered. The floor sits between those (judgement within 314-498).
SUN_FLOOR_WM2 = 450.0
CLEAR_GROWTH = 0.0135  # per hour per W/m2 above the floor
BARE_SNAP = 0.99  # this bare counts as clear: the logistic never reaches 1 by itself


def _clear_step(cover: float, slide: float, poa: float) -> float:
    x = 1 - cover
    grown = x
    if 0 < x < 1 and poa > SUN_FLOOR_WM2:
        e = math.exp(CLEAR_GROWTH * (poa - SUN_FLOOR_WM2))
        grown = x * e / (1 - x + x * e)
    x = max(x + slide, grown)
    return 0.0 if x >= BARE_SNAP else 1 - x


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
                 start_cover: float = 0.0, hold: bool = False) -> Dict[float, float]:
    """Cover 0..1 per hour, walked in order from ``start_cover``.

    ``hold``: the panels measured inactive under snow, so no slide while fully covered; only bare ground
    clears them (the next measured check sees any output first)."""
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
        elif hold and cover >= 1:
            pass
        elif temp is not None and poa is not None and temp > poa / SLIDE_M:
            cover = _clear_step(cover, slide, poa)
        out[h] = cover
    return out


# --- measured check ---------------------------------------------------------

FADE_HOURS = 6
FACTOR_MIN = 0.3
FACTOR_MAX = 1.3
RESET_LOW = 0.3
RESET_HIGH = 0.8
CLEAR_COVER = 0.2
INACTIVE_RATIO = 0.02  # below this the panels made nothing: covered, held until they do
SNOW_LOOKBACK_H = 72
COVER_LOOKBACK_H = 24  # cover outlasts the night: the last daylight hours, even yesterday's


@dataclass(frozen=True)
class Array:
    tilt_deg: float
    azimuth_deg: float
    raw_kwh: Dict[float, float]


@dataclass(frozen=True)
class Correction:
    hourly_kwh: Dict[float, float]
    raw_kwh: Dict[float, float]
    cover: Dict[float, float]
    factor: float
    ratio: Optional[float]
    window_hours: int
    cover_reset: Optional[str]
    reason: Optional[str]


def _window(measured_kwh, forecast_kwh, throttled, now_key, window, floor_kwh, lookback_h):
    """The last ``window`` usable hours before ``now_key``, at most ``lookback_h`` back."""
    used = []
    for i in range(1, lookback_h + 1):
        h = now_key - 3600 * i
        if forecast_kwh.get(h, 0.0) < floor_kwh or measured_kwh.get(h) is None or h in throttled:
            continue
        used.append(h)
        if len(used) == window:
            break
    return used


def measured_ratio(measured_kwh: Dict[float, float], forecast_kwh: Dict[float, float],
                   throttled: Set[float], now_key: float, window: int = 3,
                   floor_kwh: float = 0.05, lookback_h: int = FADE_HOURS) -> Tuple[Optional[float], int]:
    """Energy-weighted measured / forecast over the last ``window`` usable hours.

    Usable: before ``now_key``, at most ``lookback_h`` back, forecast >=
    ``floor_kwh``, measured known, not throttled. None with fewer than 2.
    """
    used = _window(measured_kwh, forecast_kwh, throttled, now_key, window, floor_kwh, lookback_h)
    if len(used) < 2:
        return None, 0
    return sum(measured_kwh[h] for h in used) / sum(forecast_kwh[h] for h in used), len(used)


def _sum(dicts: Sequence[Dict[float, float]]) -> Dict[float, float]:
    out: Dict[float, float] = {}
    for d in dicts:
        for h, v in d.items():
            out[h] = out.get(h, 0.0) + v
    return out


def correct(arrays: Sequence[Array], weather: Optional[Weather], measured_kwh: Dict[float, float],
            throttled: Set[float], now_key: float, scale: float = 1.0) -> Correction:
    """Raw forecast x (1 - snow cover) x fading conditions factor, per array, summed.

    ``hourly_kwh`` stays before ``production_scale``; ``scale`` only puts the
    measured check on the same footing as the planner.
    """
    raw = _sum([a.raw_kwh for a in arrays])
    if not arrays or weather is None:
        return Correction(dict(raw), raw, {h: 0.0 for h in raw}, 1.0, None, 0, None,
                          "no raw forecast" if not arrays else "no weather")
    hours = sorted(set(raw) | set(weather.snowfall_cm))
    covers = [cover_series(weather, a.tilt_deg, hours) for a in arrays]

    def modelled(cs):
        return _sum([{h: v * (1 - c[h]) for h, v in a.raw_kwh.items()} for a, c in zip(arrays, cs)])

    scaled_raw = {h: v * scale for h, v in raw.items()}
    ratio, n = measured_ratio(measured_kwh, scaled_raw, throttled, now_key, lookback_h=COVER_LOOKBACK_H)
    reset, factor = None, 1.0
    if ratio is not None:
        mod = modelled(covers)
        win = _window(measured_kwh, scaled_raw, throttled, now_key, 3, 0.05, COVER_LOOKBACK_H)
        cover_now = 1 - sum(mod.get(h, 0.0) * scale for h in win) / sum(scaled_raw[h] for h in win)
        snow_about = weather.snow_depth_m.get(now_key, 0.0) >= DEPTH_THRESHOLD_M or any(
            weather.snowfall_cm.get(now_key - 3600 * i, 0.0) > 0 for i in range(1, SNOW_LOOKBACK_H + 1))
        start = None
        if cover_now < CLEAR_COVER and ratio < RESET_LOW and snow_about:
            reset, start = "covered", 1 - ratio
        elif cover_now > CLEAR_COVER and ratio > RESET_HIGH:
            reset, start = "cleared", 0.0
        elif cover_now > CLEAR_COVER:
            # the model says covered and the panels say how much: trust the panels
            reset, start = "covered", 1 - ratio
        if start is not None:
            hold = reset == "covered" and ratio < INACTIVE_RATIO
            start = 1.0 if hold else start
            ahead = [h for h in hours if h > now_key]
            covers = [{**{h: c[h] for h in hours if h < now_key}, now_key: start,
                       **cover_series(weather, a.tilt_deg, ahead, start, hold)} for a, c in zip(arrays, covers)]
            factor = ratio / (1 - start) if start < 1 else 1.0
        else:
            f, _ = measured_ratio(measured_kwh, {h: v * scale for h, v in mod.items()}, throttled, now_key)
            factor = f if f is not None else 1.0
        factor = min(FACTOR_MAX, max(FACTOR_MIN, factor))

    mod = modelled(covers)
    out = {}
    for h, v in mod.items():
        ahead = (h - now_key) / 3600
        if ahead >= 0:
            out[h] = v * (1 + (factor - 1) * max(0.0, 1 - ahead / FADE_HOURS))
        else:   # an hour that is over: what came in, back on the raw footing
            out[h] = measured_kwh[h] / scale if h in measured_kwh and scale > 0 else v
    cover = {}
    for h in raw:
        tot = raw[h]
        if h < now_key and h in measured_kwh and tot * scale >= 0.05:
            # an hour that is over: the cover its production implies, not the model's guess
            cover[h] = min(1.0, max(0.0, 1 - measured_kwh[h] / (tot * scale)))
            continue
        cover[h] = (sum(a.raw_kwh.get(h, 0.0) * c.get(h, 0.0) for a, c in zip(arrays, covers)) / tot
                    if tot else sum(c.get(h, 0.0) for c in covers) / len(covers))
    return Correction(out, raw, cover, factor, ratio, n, reset, None)


FROZEN_KEEP_H = 24 * 400   # a year of hours for the Energy dashboard's past days, and a little over


def freeze(frozen: Dict[float, float], hourly_kwh: Dict[float, float], now_key: float,
           keep_h: int = FROZEN_KEEP_H) -> Dict[float, float]:
    """Each hour's corrected forecast as it stood at the first pass in that hour; later passes keep it."""
    out = {h: v for h, v in frozen.items() if h >= now_key - keep_h * 3600}
    if now_key not in out and now_key in hourly_kwh:
        out[now_key] = hourly_kwh[now_key]
    return out


def dashboard_hours(corr: Correction, frozen: Dict[float, float], now_key: float) -> Dict[float, float]:
    """What the Energy dashboard draws: a past hour's forecast as it stood (frozen; the raw forecast
    for an hour never frozen), never the production that ``hourly_kwh`` carries for it; now onwards
    the live correction."""
    past = {**{h: v for h, v in corr.raw_kwh.items() if h < now_key},
            **{h: v for h, v in frozen.items() if h < now_key}}
    return {**past, **{h: v for h, v in corr.hourly_kwh.items() if h >= now_key}}
