"""Snow cover on the panels and the measured check (corrected solar forecast)."""
import math
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _load import load, run_main  # noqa: E402

S = load("insights.snow")
TZ = ZoneInfo("Europe/Ljubljana")
T0 = datetime(2026, 12, 2, 0, tzinfo=TZ).timestamp()
H = [T0 + 3600 * i for i in range(240)]


def weather(n, snowfall=None, depth=0.1, temp=-5.0, poa=0.0):
    """n hours; snowfall {i: cm}; scalars or lists for the rest."""
    def col(v):
        return {H[i]: (v[i] if isinstance(v, list) else v) for i in range(n)}
    snow = {H[i]: (snowfall or {}).get(i, 0.0) for i in range(n)}
    return S.Weather(snowfall_cm=snow, snow_depth_m=col(depth), temp_c=col(temp), poa_wm2=col(poa))


def test_snowfall_over_threshold_covers_fully():
    c = S.cover_series(weather(4, {0: 1.2}), 30, H[:4])
    assert [c[h] for h in H[:4]] == [1.0] * 4, c


def test_light_snowfall_does_not_cover():
    c = S.cover_series(weather(2, {0: 0.5}), 30, H[:2])
    assert c[H[0]] == 0.0 and c[H[1]] == 0.0, c


def test_slides_at_pvlib_rate_when_warm_enough():
    w = weather(12, {0: 2.0}, temp=[-5.0] + [2.0] * 11, poa=[0.0] + [300.0] * 11)
    c = S.cover_series(w, 30, H[:12])
    assert abs(c[H[1]] - (1 - 0.197 * 0.5)) < 1e-9, c[H[1]]
    assert c[H[11]] == 0.0, c[H[11]]


def test_clearing_speeds_up_once_part_of_the_panel_is_bare():
    # 2 Dec at Kozolec (hand-cleaned, ~11 % bare at 10:00): cover 0.89 -> 0.35 at 11:00 (650 W/m2) -> clear by 12:00
    w = weather(3, temp=[-5.3, -4.1, -2.6], poa=[498.0, 650.0, 722.0])
    c = S.cover_series(w, 36, H[:3], start_cover=0.89)
    assert 0.1 < c[H[1]] < 0.4 and c[H[2]] == 0.0, c


def test_more_bare_clears_faster_in_the_same_sun():
    w = weather(1, temp=-4.0, poa=650.0)
    drop = {s: s - S.cover_series(w, 36, H[:1], start_cover=s)[H[0]] for s in (0.95, 0.7)}
    assert drop[0.7] > drop[0.95] + 0.1, drop


def test_fully_covered_panels_start_at_the_pvlib_rate_even_in_strong_sun():
    # nothing bare yet: only Marion's slide can open the first gap
    w = weather(1, temp=-4.0, poa=650.0)
    c = S.cover_series(w, 36, H[:1], start_cover=1.0)
    assert abs(c[H[0]] - (1 - 0.197 * math.sin(math.radians(36)))) < 1e-9, c


def test_weak_sun_keeps_the_pvlib_rate():
    # 28 Nov - 1 Dec: ~250-310 W/m2 at -1 to -6 C, the panels stayed covered for days
    w = weather(2, temp=[-1.5, -1.5], poa=[310.0, 310.0])
    c = S.cover_series(w, 36, H[:2], start_cover=1.0)
    assert abs(c[H[0]] - (1 - 0.197 * math.sin(math.radians(36)))) < 1e-9, c


def test_no_slide_when_cold_and_dark():
    c = S.cover_series(weather(6, {0: 2.0}, temp=-5.0, poa=0.0), 30, H[:6])
    assert c[H[5]] == 1.0, c


def test_bare_ground_clears():
    c = S.cover_series(weather(2, depth=0.0), 30, H[:2], start_cover=1.0)
    assert c[H[0]] == 0.0, c


def test_hours_past_the_weather_keep_last_cover():
    w = weather(4, {0: 2.0}, temp=[-5.0, 2.0, 2.0, 2.0], poa=[0.0, 300.0, 300.0, 300.0])
    c = S.cover_series(w, 30, H[:8])
    assert all(c[H[i]] == c[H[3]] for i in range(4, 8)), c
    assert 0 < c[H[3]] < 1


def test_cold_start_matches_warm_run():
    n = 72
    temp = [(-6 + 8 * math.sin(2 * math.pi * (i - 9) / 24)) for i in range(n)]
    poa = [max(0.0, 400 * math.sin(math.pi * ((i % 24) - 7) / 9)) if 7 <= i % 24 <= 16 else 0.0 for i in range(n)]
    w = weather(n, {2: 3.0, 30: 1.5}, temp=temp, poa=poa)
    whole = S.cover_series(w, 30, H[:n])
    first = S.cover_series(w, 30, H[:36])
    second = S.cover_series(w, 30, H[36:n], start_cover=first[H[35]])
    assert abs(whole[H[n - 1]] - second[H[n - 1]]) < 1e-12


def test_parse_open_meteo_keys_hours_locally():
    payload = {
        "timezone": "Europe/Ljubljana",
        "hourly": {
            "time": ["2026-12-02T00:00", "2026-12-02T01:00", "2026-12-02T02:00"],
            "snowfall": [0.0, 1.4, 0.7],
            "snow_depth": [0.05, 0.06, 0.07],
            "temperature_2m": [-3.0, -3.5, -4.0],
            "global_tilted_irradiance": [0.0, 0.0, 0.0],
        },
    }
    w = S.parse_open_meteo(payload, TZ)
    assert list(w.snowfall_cm) == H[:3]
    assert w.snowfall_cm[H[1]] == 1.4 and w.snow_depth_m[H[2]] == 0.07
    assert w.temp_c[H[0]] == -3.0 and w.poa_wm2[H[0]] == 0.0


# --- measured check and the combined correction ---------------------------

NOW = H[12]  # 12:00 local


def flat(v, n=48):
    return {H[i]: v for i in range(n)}


def test_ratio_skips_throttled_and_dark_hours():
    fc = {H[9]: 1.0, H[10]: 0.0, H[11]: 2.0, H[8]: 1.0, H[7]: 0.01}
    meas = {H[9]: 0.5, H[10]: 0.3, H[11]: 0.0, H[8]: 0.5, H[7]: 0.0}
    ratio, n = S.measured_ratio(meas, fc, {H[11]}, NOW)
    assert n == 2 and abs(ratio - 0.5) < 1e-9, (ratio, n)
    assert S.measured_ratio(meas, {h: 0.0 for h in fc}, set(), NOW) == (None, 0)


def test_collapsed_output_under_snow_sets_cover():
    raw = flat(2.0)
    w = weather(48, depth=0.05, temp=-5.0, poa=0.0)
    meas = {H[i]: 0.2 for i in (9, 10, 11)}
    c = S.correct([S.Array(30, 180, raw)], w, meas, set(), NOW)
    assert c.cover_reset == "covered", c.cover_reset
    assert abs(c.cover[NOW] - 0.9) < 1e-9 and abs(c.cover[H[13]] - 0.9) < 1e-9
    assert abs(c.factor - 1.0) < 1e-9
    assert abs(c.hourly_kwh[H[13]] - 0.2) < 1e-6, c.hourly_kwh[H[13]]


def test_hours_already_over_carry_what_was_measured():
    # today's total is the day's best estimate: what came in, plus the corrected rest
    raw = flat(2.0)
    meas = {H[i]: 1.2 for i in (9, 10, 11)}
    c = S.correct([S.Array(30, 180, raw)], weather(48, depth=0.0), meas, set(), NOW)
    assert c.hourly_kwh[H[10]] == 1.2 and c.hourly_kwh[H[8]] == 2.0, (c.hourly_kwh[H[10]], c.hourly_kwh[H[8]])
    half = S.correct([S.Array(30, 180, raw)], weather(48, depth=0.0), meas, set(), NOW, scale=0.5)
    assert abs(half.hourly_kwh[H[10]] - 2.4) < 1e-9     # back on the raw footing, as the planner scales it


def test_full_output_clears_modelled_cover():
    raw = flat(2.0)
    w = weather(48, {0: 3.0}, depth=0.05, temp=-5.0, poa=0.0)
    meas = {H[i]: 2.0 for i in (9, 10, 11)}
    c = S.correct([S.Array(30, 180, raw)], w, meas, set(), NOW)
    assert c.cover_reset == "cleared", c.cover_reset
    assert abs(c.hourly_kwh[H[14]] - 2.0) < 1e-9 and abs(c.factor - 1.0) < 1e-9


def test_conditions_factor_fades_and_clamps():
    raw = flat(2.0)
    w = weather(48, depth=0.0)
    c = S.correct([S.Array(30, 180, raw)], w, {H[i]: 1.2 for i in (9, 10, 11)}, set(), NOW)
    assert c.cover_reset is None and abs(c.factor - 0.6) < 1e-9, (c.cover_reset, c.factor)
    assert abs(c.hourly_kwh[NOW] - 1.2) < 1e-9
    assert abs(c.hourly_kwh[H[15]] - 1.6) < 1e-9
    assert abs(c.hourly_kwh[H[18]] - 2.0) < 1e-9
    assert c.hourly_kwh[H[10]] == 1.2 and c.hourly_kwh[H[8]] == 2.0  # past hours: measured, else cover only
    hi = S.correct([S.Array(30, 180, raw)], w, {H[i]: 6.0 for i in (9, 10, 11)}, set(), NOW)
    assert hi.factor == 1.3


def test_ratio_is_against_the_scaled_forecast():
    raw = flat(2.0)
    c = S.correct([S.Array(30, 180, raw)], weather(48, depth=0.0), {H[i]: 1.6 for i in (9, 10, 11)}, set(), NOW, scale=0.8)
    assert abs(c.factor - 1.0) < 1e-9 and c.cover_reset is None


def test_old_hours_do_not_count():
    # yesterday afternoon's miss says nothing about this morning
    raw = flat(2.0)
    c = S.correct([S.Array(30, 180, raw)], weather(48, depth=0.0), {H[i]: 0.2 for i in (2, 3, 4)}, set(), NOW)
    assert c.factor == 1.0 and c.cover_reset is None


def test_two_arrays_with_their_own_tilt():
    flat_a, steep = flat(1.0), flat(1.0)
    w = weather(48, {0: 3.0}, depth=0.05, temp=[-5.0] + [3.0] * 47, poa=[0.0] + [400.0] * 47)
    c = S.correct([S.Array(10, 180, flat_a), S.Array(60, 180, steep)], w, {}, set(), H[1])
    lo = S.correct([S.Array(10, 180, flat_a)], w, {}, set(), H[1])
    hi = S.correct([S.Array(60, 180, steep)], w, {}, set(), H[1])
    assert hi.hourly_kwh[H[3]] > lo.hourly_kwh[H[3]]
    assert abs(c.hourly_kwh[H[3]] - (lo.hourly_kwh[H[3]] + hi.hourly_kwh[H[3]])) < 1e-12


def test_no_weather_passes_raw_through():
    a, b = flat(1.0), flat(0.5)
    c = S.correct([S.Array(30, 180, a), S.Array(30, 90, b)], None, {}, set(), NOW)
    assert c.hourly_kwh[NOW] == 1.5 and c.reason == "no weather"


def test_partial_output_under_modelled_cover_follows_the_measurement():
    # model says fully covered, panels make half: the next hours must not stay at zero
    raw = flat(2.0)
    w = weather(48, {0: 3.0}, depth=0.05, temp=-5.0, poa=0.0)
    c = S.correct([S.Array(30, 180, raw)], w, {H[i]: 1.0 for i in (9, 10, 11)}, set(), NOW)
    assert c.cover_reset == "covered" and abs(c.hourly_kwh[H[13]] - 1.0) < 1e-9, (c.cover_reset, c.hourly_kwh[H[13]])


def test_inactive_panels_wait_for_output_before_clearing():
    # Home 3 Dec: 0 W at noon under snow, sun strong enough to slide - the slide is a guess, the
    # panels say nothing has opened yet; only output (or bare ground, or the next check) moves it
    raw = flat(2.0)
    w = weather(48, depth=0.05, temp=2.0, poa=700.0)
    inactive = S.correct([S.Array(30, 180, raw)], w, {H[i]: 0.0 for i in (9, 10, 11)}, set(), NOW)
    assert inactive.cover_reset == "covered", inactive.cover_reset
    assert all(inactive.hourly_kwh[H[i]] == 0.0 for i in range(12, 48)), [inactive.hourly_kwh[H[i]] for i in (13, 16, 30)]
    gap = S.correct([S.Array(30, 180, raw)], w, {H[i]: 0.2 for i in (9, 10, 11)}, set(), NOW)
    assert gap.hourly_kwh[H[16]] > 1.0, gap.hourly_kwh[H[16]]     # a gap is open: it clears as before
    thaw = S.correct([S.Array(30, 180, raw)], weather(48, depth=[0.05] * 20 + [0.0] * 28, temp=2.0, poa=700.0),
                     {H[i]: 0.0 for i in (9, 10, 11)}, set(), NOW)
    assert thaw.hourly_kwh[H[21]] == 2.0, thaw.hourly_kwh[H[21]]  # bare ground still clears


def test_yesterdays_covered_panels_carry_into_the_night():
    # ice the model cannot see: yesterday afternoon made 5 %, the plan at midnight must know
    raw = flat(2.0, 72)
    raw.update({H[i]: 0.0 for i in range(72) if not 8 <= i % 24 <= 15})
    w = weather(72, depth=0.08, temp=-6.0, poa=0.0)
    meas = {H[i]: 0.1 for i in (13, 14, 15)}
    c = S.correct([S.Array(36, 174, raw)], w, meas, set(), H[24])
    assert c.cover_reset == "covered", c.cover_reset
    assert abs(c.hourly_kwh[H[34]] - 0.1) < 1e-9, c.hourly_kwh[H[34]]


def test_past_cover_is_what_the_measurement_implies():
    # Home 2 Dec: the model said clear all morning, the panels gave nothing - the past cover says so
    raw = flat(2.0)
    meas = {H[9]: 0.0, H[10]: 0.5, H[11]: 2.4}
    c = S.correct([S.Array(30, 180, raw)], weather(48, depth=0.0), meas, set(), NOW)
    assert (c.cover[H[9]], c.cover[H[10]], c.cover[H[11]]) == (1.0, 0.75, 0.0), (c.cover[H[9]], c.cover[H[10]], c.cover[H[11]])
    assert c.cover[H[8]] == 0.0                              # no measurement: the model's
    dark = S.correct([S.Array(30, 180, {**raw, H[9]: 0.01})], weather(48, depth=0.0), meas, set(), NOW)
    assert dark.cover[H[9]] == 0.0                           # too little forecast to say


def test_an_hour_freezes_at_its_first_pass_and_keeps_that_value():
    f = S.freeze({}, {NOW: 1.5, H[13]: 2.0}, NOW)
    assert f == {NOW: 1.5}, f
    f = S.freeze(f, {NOW: 0.4, H[13]: 2.0}, NOW)          # a later pass in the same hour changes nothing
    assert f == {NOW: 1.5}, f
    f = S.freeze(f, {H[13]: 0.9}, H[13])
    assert f == {NOW: 1.5, H[13]: 0.9}, f


def test_frozen_hours_older_than_the_keep_are_dropped():
    f = S.freeze({H[0]: 1.0, H[10]: 1.0}, {NOW: 1.0}, NOW, keep_h=5)
    assert sorted(f) == [H[10], NOW], sorted(f)


def test_dashboard_past_hours_are_the_frozen_forecast_else_raw():
    # the Energy dashboard compares production with the forecast as it stood, never with production
    corr = S.Correction({H[9]: 1.2, H[10]: 1.2, NOW: 0.5, H[13]: 0.6}, {H[9]: 2.0, H[10]: 2.0, NOW: 2.0, H[13]: 2.0},
                        {}, 1.0, None, 0, None, None)
    out = S.dashboard_hours(corr, {H[10]: 0.7, H[3]: 0.0}, NOW)
    assert out == {H[3]: 0.0, H[9]: 2.0, H[10]: 0.7, NOW: 0.5, H[13]: 0.6}, out


if __name__ == "__main__":
    run_main(globals())
