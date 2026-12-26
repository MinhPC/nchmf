from datetime import datetime

import pytest
from conftest import TZ
from nchmf import parser


def _record(hour, day="2026-12-26", **extra):
    return {"ForecastDate": f"{day}T00:00:00", "ForecastHour": hour, **extra}


@pytest.mark.parametrize(
    ("text", "condition"),
    [
        ("Nhiều mây, có mưa rào và dông", "lightning-rainy"),
        ("Nhiều mây, có mưa nhỏ", "rainy"),
        ("Nhiều mây, không mưa; trời rét", "cloudy"),
        ("Ít mây, đêm có sương mù", "fog"),
        ("Mây thay đổi, ngày nắng", "partlycloudy"),
        ("Ít mây, trời nắng", "sunny"),
    ],
)
def test_map_condition(text, condition):
    assert parser.map_condition(text) == condition


def test_transform_splits_hourly_and_daily():
    data = parser.transform(
        {
            "Station": {"Name": "Phường Hòa Xuân\n"},
            "Forecasts": [
                _record(13, T2m=20.4),
                _record(99, Tmax=23, Tmin=17),
            ],
        }
    )
    assert data["location"] == "Phường Hòa Xuân"
    assert data["hourly"][0]["temp"] == 20
    assert data["hourly"][0]["datetime"] == "2026-12-26T13:00:00+07:00"
    assert (data["daily"][0]["temperature"], data["daily"][0]["templow"]) == (23, 17)


def test_transform_drops_templow_only_on_incomplete_last_day():
    data = parser.transform(
        {
            "Forecasts": [
                _record(99, "2026-12-26", Tmax=21, Tmin=21),
                _record(99, "2026-12-27", Tmax=20, Tmin=20),
            ]
        }
    )
    assert [d["templow"] for d in data["daily"]] == [21, None]


def test_parse_obs_calm_wind():
    obs = parser.parse_obs([{"Current_Temp": 20.0, "Wind": "Lặng gió"}])
    assert (obs["wind_speed"], obs["wind_dir"], obs["wind_bearing"]) == (
        0.0,
        "Lặng gió",
        None,
    )


def test_parse_obs_without_temperature():
    assert parser.parse_obs([{"Wind": "Lặng gió"}]) == {}


FORECAST_POINT = {
    "temp": 21,
    "wind_speed": 7.0,
    "wind_dir": "Tây",
    "wind_bearing": 284.0,
    "condition_text": "Có mưa vừa",
    "cloud": 1.0,
}


def test_merge_calm_observation_replaces_forecast_wind():
    obs = parser.parse_obs([{"Current_Temp": 20.0, "Wind": "Lặng gió"}])
    current = parser.merge_current(FORECAST_POINT, obs)
    assert current["wind_speed"] == 0.0
    assert current["wind_dir"] == "Lặng gió"
    assert current["wind_bearing"] is None
    assert current["condition_text"] == "Có mưa vừa"
    assert current["cloud"] == 1.0


def test_merge_unreadable_wind_keeps_forecast_wind():
    obs = parser.parse_obs([{"Current_Temp": 20.0, "Wind": ""}])
    current = parser.merge_current(FORECAST_POINT, obs)
    assert current["temp"] == 20
    assert (current["wind_speed"], current["wind_dir"], current["wind_bearing"]) == (
        7.0,
        "Tây",
        284.0,
    )


@pytest.mark.parametrize(
    ("now", "obs_time", "expected"),
    [
        (datetime(2026, 12, 26, 7, 41), "7", datetime(2026, 12, 26, 7)),
        (datetime(2026, 12, 26, 0, 10), "23", datetime(2026, 12, 25, 23)),
        (datetime(2026, 12, 26, 6, 59), "7", datetime(2026, 12, 26, 7)),
    ],
)
def test_observation_datetime(now, obs_time, expected):
    result = parser.observation_datetime(now.replace(tzinfo=TZ), obs_time)
    assert result == expected.replace(tzinfo=TZ)


@pytest.mark.parametrize("obs_time", [None, "", "25"])
def test_observation_datetime_unreadable(obs_time):
    assert parser.observation_datetime(datetime(2026, 12, 26), obs_time) is None
