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


def _point(hour, precipitation=0.0, condition="cloudy", day=26):
    return {
        "datetime": datetime(2026, 12, day, hour, tzinfo=TZ).isoformat(),
        "precipitation": precipitation,
        "condition": condition,
    }


NOW = datetime(2026, 12, 26, 8, tzinfo=TZ)


@pytest.mark.parametrize(
    "rainy_point",
    [_point(13, precipitation=5.4), _point(13, condition="rainy")],
)
def test_next_rain_point(rainy_point):
    hourly = [_point(7, precipitation=9), rainy_point, _point(19, precipitation=9)]
    assert parser.next_rain_point(hourly, NOW.replace(hour=13)) == rainy_point


@pytest.mark.parametrize("hour", [13, 18, 23])
def test_next_rain_point_keeps_running_slot(hour):
    last = _point(19 if hour == 23 else 13, 5)
    hourly = [_point(7), last] + ([] if hour == 23 else [_point(19)])
    assert parser.next_rain_point(hourly, NOW.replace(hour=hour, minute=5)) == last


def test_next_rain_point_observed_rain():
    obs = {"condition": "rainy", "obs_time": 8, "precipitation": 1.0}
    point = parser.next_rain_point([], NOW, obs)
    assert point["datetime"] == NOW.isoformat()
    dry = {"condition": "cloudy", "precipitation": 9}
    assert parser.next_rain_point([], NOW, dry) is None


def test_collect_warnings():
    records = [
        {"datetime": "2026-12-25T00:00:00+07:00", "warning": "cũ"},
        {"datetime": "2026-12-26T07:00:00+07:00", "warning": None},
        {"datetime": "2026-12-26T19:00:00+07:00", "warning": "mưa to"},
        {"datetime": "2026-12-26T00:00:00+07:00", "warning": "mưa to"},
        {"datetime": "2026-12-27T00:00:00+07:00", "warning": "lũ"},
    ]
    days = (NOW.date(), NOW.date().replace(day=27))
    assert parser.collect_warnings(records, days) == "mưa to; lũ"
    assert parser.collect_warnings(records[:2], days) is None


def test_next_rain_point_ignores_dry_and_old_forecast():
    assert parser.next_rain_point([_point(13, precipitation=0.01)], NOW) is None
    assert parser.next_rain_point([_point(13, 9, day=25)], NOW) is None


def test_daily_for_picks_by_date_not_position():
    daily = [
        {"datetime": "2026-12-25T00:00:00+07:00", "temperature": 1},
        {"datetime": "2026-12-26T00:00:00+07:00", "temperature": 2},
    ]
    assert parser.daily_for(daily, NOW.date())["temperature"] == 2
    assert parser.daily_for([], NOW.date()) == {}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (None, (None, None)),
        ("Cảnh báo bão số 3", ("storm", "severe")),
        ("Nguy cơ lũ quét, sạt lở", ("flood", "severe")),
        ("Cảnh báo nắng nóng", ("heat", "moderate")),
        ("Cảnh báo gió mạnh", ("other", "minor")),
        ("Tổng lượng mưa tích lũy 30-60mm", ("other", "minor")),
        ("Mưa to, lượng mưa tích lũy trên 80mm", ("heavy_rain", "moderate")),
        ("Cảnh báo lụt trên diện rộng", ("flood", "severe")),
        ("Lũ trên các sông", ("flood", "severe")),
    ],
)
def test_classify_warning(text, expected):
    assert parser.classify_warning(text) == expected


def test_apparent_temperature():
    assert parser.apparent_temperature(None, 80) is None
    calm = parser.apparent_temperature(30, 80, 0)
    assert calm > 30
    assert parser.apparent_temperature(30, 80, 5) == pytest.approx(calm - 3.5)


@pytest.mark.parametrize("obs_time", [None, "", "25"])
def test_observation_datetime_unreadable(obs_time):
    assert parser.observation_datetime(datetime(2026, 12, 26), obs_time) is None
