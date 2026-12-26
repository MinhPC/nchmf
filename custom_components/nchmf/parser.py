"""Chuyển JSON của WeatherApiService (khituongvietnam.gov.vn) -> dữ liệu có cấu trúc.

`transform` là hàm THUẦN (pure), không đụng event loop và không phụ thuộc HA
ngoài `homeassistant.util.dt` -> test được ngoài Home Assistant (xem CLAUDE.md mục 9).
"""
from __future__ import annotations

import math
import re
import unicodedata
from datetime import date, datetime, timedelta

from homeassistant.util import dt as dt_util

from .const import ICON_BASE, RAIN_SOON_PRECIP_MM

# ForecastHour == 99 là bản ghi TỔNG HỢP THEO NGÀY (Tmax/Tmin);
# các giá trị khác (1/7/13/19) là điểm dự báo TRONG NGÀY (T2m).
DAILY_HOUR = 99


def map_condition(text: str) -> str:
    """Map mô tả tiếng Việt (Weather_Text) -> mã điều kiện chuẩn của Home Assistant."""
    c = (text or "").lower()
    # "không mưa" = KHÔNG có mưa -> đừng để chuỗi con "mưa" kích hoạt nhánh rainy.
    # (API mô tả "Nhiều mây, không mưa" -> phải ra cloudy, không phải rainy)
    has_rain = "mưa" in c and "không mưa" not in c
    if has_rain and ("dông" in c or "dong" in c):
        return "lightning-rainy"
    if has_rain:
        return "rainy"
    # "mù" trần cũng khớp chuỗi con "mùa" (vd "chuyển mùa") -> loại trừ như guard
    # "không mưa" ở trên, chỉ nhận sương mù / trời mù thực sự.
    if "sương mù" in c or ("mù" in c and "mùa" not in c):
        return "fog"
    if "nhiều mây" in c:
        return "cloudy"
    # "Mây thay đổi" = mây biến động, nắng ngắt quãng -> partlycloudy, KHÔNG phải
    # sunny (dù có chữ "nắng" đứng sau) -> phải xét trước nhánh "nắng".
    if "thay đổi" in c or "mây rải rác" in c:
        return "partlycloudy"
    if "ít mây" in c:
        return "sunny"
    if "quang" in c:  # "trời quang"
        return "sunny"
    if "nắng" in c:
        return "sunny"
    if "mây" in c:
        return "partlycloudy"
    return "partlycloudy"


# 8 hướng la bàn tiếng Việt (từ Direction theo độ) để hiển thị.
_DIRS = ["Bắc", "Đông bắc", "Đông", "Đông nam", "Nam", "Tây nam", "Tây", "Tây bắc"]


def wind_direction(deg) -> str:
    """Đổi Direction (độ) -> nhãn hướng tiếng Việt. '' nếu None."""
    if deg is None:
        return ""
    return _DIRS[round(float(deg) / 45) % 8]


# Hướng gió TIẾNG VIỆT -> độ (la bàn 16 hướng), cho chuỗi Wind của quan trắc
# ("Gió nam đông nam - tốc độ: 1 m/s"). Xếp cụm 3 chữ trước 2 chữ trước 1 chữ.
_WIND_BEARINGS_VN = [
    ("bắc đông bắc", 22), ("đông đông bắc", 67), ("đông đông nam", 112),
    ("nam đông nam", 157), ("nam tây nam", 202), ("tây tây nam", 247),
    ("tây tây bắc", 292), ("bắc tây bắc", 337),
    ("đông bắc", 45), ("đông nam", 135), ("tây nam", 225), ("tây bắc", 315),
    ("bắc", 0), ("đông", 90), ("nam", 180), ("tây", 270),
]


def wind_bearing_vn(label: str):
    """'nam đông nam' -> 157. None nếu không nhận ra."""
    c = (label or "").lower()
    for phrase, deg in _WIND_BEARINGS_VN:
        if phrase in c:
            return deg
    return None


def _round_int(v):
    """None-safe: làm tròn về int, giữ None nếu thiếu."""
    return int(round(float(v))) if v is not None else None


def _iso_day(date_str: str | None) -> datetime | None:
    """'2026-07-07T00:00:00' -> đầu ngày theo giờ địa phương."""
    if not date_str:
        return None
    try:
        d = datetime.fromisoformat(date_str)
    except ValueError:
        return None
    return dt_util.start_of_local_day(d)


def transform(payload: dict) -> dict:
    """JSON API -> dict `coordinator.data` (xem CLAUDE.md mục 5)."""
    station = payload.get("Station") or {}
    forecasts = payload.get("Forecasts") or []

    hourly: list[dict] = []
    daily: list[dict] = []
    for f in forecasts:
        hour = f.get("ForecastHour")
        text = f.get("Weather_Text") or ""
        icon = f.get("Icon")
        base_day = _iso_day(f.get("ForecastDate"))
        # Field PoP của API KHÔNG phải xác suất mưa (96 đi với ngày không mưa) -> bỏ qua.
        common = {
            "humidity": _round_int(f.get("RH")),
            "wind_speed": f.get("Speed"),
            "wind_bearing": f.get("Direction"),
            "wind_dir": wind_direction(f.get("Direction")),
            "precipitation": f.get("Prec"),
            "cloud": f.get("Cloud"),
            "condition_text": text,
            "condition": map_condition(text),
            "icon": (ICON_BASE + icon) if icon else None,
            "warning": (f.get("Weather_War") or "").strip() or None,
        }
        if hour == DAILY_HOUR:
            daily.append(
                {
                    "datetime": base_day.isoformat() if base_day else None,
                    "temperature": _round_int(f.get("Tmax")),
                    "templow": _round_int(f.get("Tmin")),
                    **common,
                }
            )
        else:
            when = base_day + timedelta(hours=hour) if base_day and hour is not None else None
            hourly.append(
                {
                    "datetime": when.isoformat() if when else None,
                    "hour": hour,
                    "temp": _round_int(f.get("T2m")),
                    **common,
                }
            )

    daily.sort(key=lambda d: d["datetime"] or "")
    # Ngày cuối của chuỗi thường thiếu dữ liệu (API trả Tmax == Tmin) -> bỏ templow.
    if daily and daily[-1]["templow"] == daily[-1]["temperature"]:
        daily[-1]["templow"] = None
    hourly.sort(key=lambda h: h["hour"] if h["hour"] is not None else 0)

    return {
        "location": (station.get("Name") or "").strip() or "NCHMF",
        "province": (station.get("ProvinceName") or "").strip(),
        "station_id": station.get("StationID"),
        "lat": station.get("StationLat"),
        "lon": station.get("StationLon"),
        "hourly": hourly,
        "daily": daily,
    }


def pick_current(hourly: list[dict], now_hour: int) -> dict:
    """Chọn điểm trong ngày gần giờ hiện tại nhất làm 'hiện tại'. {} nếu rỗng."""
    if not hourly:
        return {}
    return min(hourly, key=lambda h: abs((h.get("hour") or 0) - now_hour))


def merge_current(fc_current: dict, obs: dict) -> dict:
    """Đè quan trắc lên điểm dự báo, chỉ với field CÓ giá trị.

    Gió đi theo CỤM: quan trắc có tốc độ thì lấy cả tốc độ/nhãn/độ của quan trắc
    (lặng gió -> độ = None), không thì giữ cả cụm của dự báo -> không trộn lẫn.
    """
    wind_keys = ("wind_speed", "wind_dir", "wind_bearing")
    out = dict(fc_current)
    out.update(
        {
            k: v
            for k, v in obs.items()
            if k not in wind_keys and v is not None and v != ""
        }
    )
    if obs.get("wind_speed") is not None:
        out.update({k: obs.get(k) for k in wind_keys})
    return out


def observation_datetime(now: datetime, obs_time) -> datetime | None:
    """Giờ quan trắc (0..23) -> datetime. None nếu không đọc được.

    Giờ nằm ở tương lai quá 1 tiếng (vd 00:10 mà obs_time = 23) là của hôm qua.
    """
    try:
        when = now.replace(hour=int(obs_time), minute=0, second=0, microsecond=0)
    except (ValueError, TypeError):
        return None
    if when - now > timedelta(hours=1):
        when -= timedelta(days=1)
    return when


def _wind_from_text(text: str):
    """'Gió nam đông nam - tốc độ: 1 m/s' -> (speed:float|None, dir_label, bearing)."""
    if "lặng gió" in (text or "").lower():
        return 0.0, "Lặng gió", None
    speed = None
    m = re.search(r"tốc\s*độ\s*:?\s*([\d.,]+)\s*m/s", text or "")
    if m:
        speed = float(m.group(1).replace(",", "."))
    dir_label = ""
    dm = re.search(r"[Gg]ió\s+(.+?)\s*-\s*tốc", text or "")
    if dm:
        dir_label = dm.group(1).strip()
    return speed, dir_label, wind_bearing_vn(dir_label)


def parse_obs(payload) -> dict:
    """JSON quan trắc thời gian thực (api/wetherlocal) -> dict 'current'.

    Trả {} nếu thiếu nhiệt độ (coi như không có quan trắc -> fallback forecast).
    Khoá khớp với điểm hourly để merge đè lên forecast.
    """
    o = payload[0] if isinstance(payload, list) and payload else payload
    if not isinstance(o, dict):
        return {}
    temp = o.get("Current_Temp")
    if temp is None:
        return {}
    text = o.get("Weather_Text") or ""
    speed, wdir, bearing = _wind_from_text(o.get("Wind") or "")
    icon = o.get("Icon")
    return {
        "temp": _round_int(temp),
        "humidity": _round_int(o.get("Humidity")),
        "wind_speed": speed,
        "wind_dir": wdir,
        "wind_bearing": bearing,
        "precipitation": o.get("Rainfall"),
        # Tầm nhìn xa (km) — API thường trả null cho điểm phường, khi có số thì
        # nuôi native_visibility của weather entity. None -> weather về None (vô hại).
        "visibility": o.get("Visibility"),
        "condition": map_condition(text) if text else None,
        "condition_text": text,
        "icon": (ICON_BASE + icon) if icon else None,
        # Name = tên TRẠM gần nhất ("Hải Châu (Tp Đà Nẵng)"); StationName = PHƯỜNG
        # thật của điểm quan trắc ("Phường Hòa Xuân") -> phơi cả hai.
        "obs_station": (o.get("Name") or "").strip(),
        "obs_ward": (o.get("StationName") or "").strip() or None,
        "obs_time": o.get("TimeObservation"),
    }


def apparent_temperature(temp_c, humidity, wind_speed_ms=None):
    """Nhiệt độ cảm nhận ("feels like") theo công thức Apparent Temperature của
    BOM (Úc): kết hợp độ ẩm (nóng ẩm oi bức) và gió (làm mát) — không cần field
    API mới, chỉ dùng temp/humidity/wind đã có sẵn. None nếu thiếu temp/humidity.
    """
    if temp_c is None or humidity is None:
        return None
    wind = wind_speed_ms or 0
    vapor_pressure = (humidity / 100) * 6.105 * math.exp(
        17.27 * temp_c / (237.7 + temp_c)
    )
    at = temp_c + 0.33 * vapor_pressure - 0.70 * wind - 4.00
    return round(at, 1)


# Phân loại cảnh báo (Weather_War) theo loại + mức độ, để automation lọc được
# (vd chỉ báo khi có bão/lũ, bỏ qua cảnh báo nắng nóng nhẹ). Thứ tự kiểm tra ưu
# tiên loại NGUY HIỂM cao trước ("mưa lớn" có thể xuất hiện cùng câu với "lũ").
_WARNING_RULES = [
    (("bão", "áp thấp nhiệt đới"), "storm", "severe"),
    (("lũ", "lụt", "sạt lở", "ngập"), "flood", "severe"),
    (("giông", "dông", "lốc", "sét", "mưa đá"), "thunderstorm", "moderate"),
    (("mưa lớn", "mưa to"), "heavy_rain", "moderate"),
    (("nắng nóng",), "heat", "moderate"),
    (("rét đậm", "rét hại", "sương muối", "sương giá"), "cold", "moderate"),
    (("sương mù",), "fog", "minor"),
]


def classify_warning(text: str | None) -> tuple[str | None, str | None]:
    """Weather_War (tiếng Việt) -> (loại, mức độ). (None, None) nếu không có
    cảnh báo. Mức độ: severe / moderate / minor."""
    if not text:
        return None, None
    # NFC + khớp NGUYÊN TỪ: "lũ" không được khớp "lũy" (mưa tích lũy).
    c = unicodedata.normalize("NFC", text).lower()
    for keywords, wtype, severity in _WARNING_RULES:
        if any(re.search(rf"\b{kw}\b", c) for kw in keywords):
            return wtype, severity
    return "other", "minor"


def collect_warnings(records: list[dict], days: tuple[date, ...]) -> str | None:
    """Gộp `warning` (khử trùng) của mọi bản ghi thuộc các ngày `days`. None nếu
    không có."""
    prefixes = tuple(d.isoformat() for d in days)
    texts = dict.fromkeys(
        r["warning"]
        for r in records
        if r.get("warning") and (r.get("datetime") or "").startswith(prefixes)
    )
    return "; ".join(texts) or None


_RAIN_CONDITIONS = ("rainy", "lightning-rainy")


def next_rain_point(
    hourly: list[dict],
    now: datetime,
    obs: dict | None = None,
    precip_mm: float = RAIN_SOON_PRECIP_MM,
) -> dict | None:
    """Mưa đang diễn ra hoặc sắp tới trong hôm nay. None nếu không có.

    Quan trắc mô tả đang mưa -> trả luôn (không xét `Rainfall` vì chưa rõ là
    lượng tích luỹ trong bao lâu). Nếu không, trả mốc dự báo SỚM NHẤT còn hiệu
    lực có mưa: lượng mưa > `precip_mm` hoặc mô tả là có mưa. Mốc còn hiệu lực
    cho tới mốc kế tiếp (mốc cuối: hết ngày).

    So theo ngày của datetime để forecast cũ của hôm qua không bị coi là mốc
    sắp tới.
    """
    if obs and obs.get("condition") in _RAIN_CONDITIONS:
        when = observation_datetime(now, obs.get("obs_time")) or now
        return {**obs, "datetime": when.isoformat()}
    points = sorted(
        (
            (datetime.fromisoformat(h["datetime"]), h)
            for h in hourly
            if h.get("datetime")
        ),
        key=lambda p: p[0],
    )
    for i, (when, h) in enumerate(points):
        ends = points[i + 1][0] if i + 1 < len(points) else None
        if when.date() != now.date() or (ends and ends <= now):
            continue
        if (h.get("precipitation") or 0) > precip_mm or h.get(
            "condition"
        ) in _RAIN_CONDITIONS:
            return h
    return None


def daily_for(daily: list[dict], day: date) -> dict:
    """Bản ghi daily của ngày `day`. {} nếu không có."""
    prefix = day.isoformat()
    return next(
        (d for d in daily if (d.get("datetime") or "").startswith(prefix)), {}
    )


def haversine_km(lat1, lon1, lat2, lon2) -> float:
    """Khoảng cách đường chim bay (km) giữa hai điểm lat/lon."""
    r1, r2 = math.radians(lat1), math.radians(lat2)
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(r1) * math.cos(r2) * math.sin(dlon / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(a))


def sample_points(lat: float, lon: float, rings=(2.0, 4.0)) -> list[tuple[float, float]]:
    """Điểm tâm + các vòng (bán kính km) theo 8 hướng, để dò trạm lân cận.

    API chỉ trả TRẠM GẦN NHẤT cho mỗi lat/lon, nên phải quét quanh tâm để lộ
    các trạm phường kế bên (mỗi phường ~2km). Trả list (lat, lon).
    """
    pts = [(lat, lon)]
    cos_lat = math.cos(math.radians(lat)) or 1e-9
    for r_km in rings:
        dlat = r_km / 111.0
        dlon = r_km / (111.0 * cos_lat)
        for ang in range(0, 360, 45):
            a = math.radians(ang)
            pts.append((lat + dlat * math.cos(a), lon + dlon * math.sin(a)))
    return pts


def rank_stations(lat: float, lon: float, stations: list[dict], limit: int = 5) -> list[dict]:
    """Gom trạm theo StationID (khử trùng), xếp theo khoảng cách tới (lat, lon).

    `stations` là list các dict Station thô từ API. Trả tối đa `limit` phần tử
    dạng {id, name, province, lat, lon, distance_km} đã sắp gần→xa.
    """
    seen: dict[str, dict] = {}
    for s in stations:
        if not s:
            continue
        sid = s.get("StationID")
        slat, slon = s.get("StationLat"), s.get("StationLon")
        if sid is None or slat is None or slon is None or sid in seen:
            continue
        seen[sid] = {
            "id": sid,
            "name": (s.get("Name") or "").strip(),
            "province": s.get("ProvinceName") or "",
            "lat": round(float(slat), 5),
            "lon": round(float(slon), 5),
            "distance_km": round(haversine_km(lat, lon, float(slat), float(slon)), 1),
        }
    return sorted(seen.values(), key=lambda x: x["distance_km"])[:limit]
