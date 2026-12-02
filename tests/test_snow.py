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


if __name__ == "__main__":
    run_main(globals())
