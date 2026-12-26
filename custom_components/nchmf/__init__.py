"""NCHMF weather integration (config entry, chọn địa điểm theo lat/lon qua UI)."""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailed,
)
from homeassistant.util import dt as dt_util

from .const import (
    API_URL,
    CONF_LAT,
    CONF_LON,
    CONF_NAME,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL_MINUTES,
    DOMAIN,
    ISSUE_NO_DATA,
    OBS_URL,
    STALE_MAX_HOURS,
    USER_AGENT,
)
from .parser import (
    apparent_temperature,
    classify_warning,
    collect_warnings,
    merge_current,
    next_rain_point,
    observation_datetime,
    parse_obs,
    pick_current,
    rank_stations,
    sample_points,
    transform,
)

_LOGGER = logging.getLogger(__name__)

PLATFORMS = ["weather", "sensor", "binary_sensor"]


async def async_fetch_json(hass: HomeAssistant, lat, lon) -> dict:
    """Gọi API dự báo theo lat/lon (cert hợp lệ -> verify SSL bình thường)."""
    session = async_get_clientsession(hass)
    async with asyncio.timeout(30):
        async with session.get(
            API_URL,
            params={"lat": lat, "lon": lon},
            headers={"User-Agent": USER_AGENT},
        ) as resp:
            resp.raise_for_status()
            return await resp.json()


async def async_fetch_obs(hass: HomeAssistant, lat, lon):
    """Gọi API quan trắc thời gian thực (trạm gần nhất). Param 'Lat'/'Lon' viết hoa."""
    session = async_get_clientsession(hass)
    async with asyncio.timeout(30):
        async with session.get(
            OBS_URL,
            params={"Lat": lat, "Lon": lon},
            headers={"User-Agent": USER_AGENT},
        ) as resp:
            resp.raise_for_status()
            return await resp.json()


async def async_discover_stations(
    hass: HomeAssistant, lat, lon, limit: int = 5
) -> list[dict]:
    """Dò các trạm/phường gần (lat, lon) để người dùng chọn trong config flow.

    API chỉ trả trạm gần nhất mỗi lần gọi -> quét đồng thời tâm + 2 vòng quanh
    tâm, khử trùng theo StationID, xếp theo khoảng cách. Trả tối đa `limit` trạm
    dạng {id, name, province, lat, lon, distance_km}. Mọi lần gọi đều lỗi ->
    raise lỗi đầu tiên (để config flow báo cannot_connect).
    """
    session = async_get_clientsession(hass)

    async def _one(la, lo):
        async with asyncio.timeout(15):
            async with session.get(
                API_URL,
                params={"lat": la, "lon": lo},
                headers={"User-Agent": USER_AGENT},
            ) as resp:
                resp.raise_for_status()
                return (await resp.json()).get("Station")

    points = sample_points(lat, lon)
    results = await asyncio.gather(
        *(_one(la, lo) for la, lo in points), return_exceptions=True
    )
    errors = [r for r in results if isinstance(r, BaseException)]
    if len(errors) == len(results):
        raise errors[0]
    stations = [r for r in results if r and not isinstance(r, BaseException)]
    return rank_stations(lat, lon, stations, limit)


class NchmfCoordinator(DataUpdateCoordinator):
    """Gọi + chuẩn hoá JSON API, chia sẻ cho weather và sensor."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        minutes = entry.options.get(
            CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL_MINUTES
        )
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN} {entry.title}",
            update_interval=timedelta(minutes=minutes),
            config_entry=entry,
        )
        self._lat = entry.data[CONF_LAT]
        self._lon = entry.data[CONF_LON]
        self._forecast_ok_at = None  # lần cuối lấy + chuẩn hoá forecast thành công

    async def _async_update_data(self) -> dict:
        # Forecast (bắt buộc) + quan trắc thời gian thực (tuỳ chọn) gọi SONG SONG.
        forecast_payload, obs_payload = await asyncio.gather(
            async_fetch_json(self.hass, self._lat, self._lon),
            async_fetch_obs(self.hass, self._lat, self._lon),
            return_exceptions=True,
        )

        obs: dict = {}
        if not isinstance(obs_payload, Exception):
            try:
                obs = parse_obs(obs_payload)
            except Exception:  # noqa: BLE001
                obs = {}
        now = dt_util.now()

        if isinstance(forecast_payload, Exception):
            return self._keep_last(f"Lỗi gọi API KTTV: {forecast_payload}", now, obs)

        try:
            data = transform(forecast_payload)
        except Exception as err:  # noqa: BLE001
            return self._keep_last(f"Lỗi chuẩn hoá JSON KTTV: {err}", now, obs, err)

        self._forecast_ok_at = dt_util.utcnow()
        data["stale"] = False
        self._set_current(data, now, obs)
        data["rain_soon"] = next_rain_point(data["hourly"], now, obs)
        self._check_health(data)
        return data

    @staticmethod
    def _set_current(data: dict, now, obs: dict) -> None:
        """'current': ưu tiên QUAN TRẮC thật (trạm gần nhất); nếu thiếu -> dùng điểm
        dự báo gần giờ hiện tại."""
        fc_current = pick_current(data["hourly"], now.hour)
        current = merge_current(fc_current, obs) if obs else dict(fc_current)
        current["apparent_temp"] = apparent_temperature(
            current.get("temp"), current.get("humidity"), current.get("wind_speed")
        )
        data["current"] = current
        NchmfCoordinator._set_warning(data, now)
        data["current_source"] = "observation" if obs else "forecast"
        when = observation_datetime(now, obs.get("obs_time")) if obs else None
        data["update_time"] = (
            when.isoformat() if when else data["current"].get("datetime")
        )

    @staticmethod
    def _set_warning(data: dict, now) -> None:
        """Cảnh báo lấy từ MỌI mốc + bản ghi ngày của hôm nay và ngày mai, không
        chỉ mốc đang là 'current'. Gán dict mới để không sửa data lần trước."""
        today = now.date()
        text = collect_warnings(
            data["hourly"] + data["daily"], (today, today + timedelta(days=1))
        )
        wtype, severity = classify_warning(text)
        data["current"] = {
            **data["current"],
            "warning": text,
            "warning_type": wtype,
            "warning_severity": severity,
        }

    def _keep_last(
        self, msg: str, now, obs: dict, err: Exception | None = None
    ) -> dict:
        """Forecast lỗi: giữ forecast lần trước (đánh dấu stale), vẫn cập nhật
        quan trắc nếu lấy được. Chưa có dữ liệu, hoặc forecast cũ quá
        STALE_MAX_HOURS -> UpdateFailed (entity unavailable)."""
        max_age = timedelta(hours=STALE_MAX_HOURS)
        if (
            not self.data
            or self._forecast_ok_at is None
            or dt_util.utcnow() - self._forecast_ok_at > max_age
        ):
            raise UpdateFailed(msg) from err
        if not self.data.get("stale"):
            _LOGGER.warning("%s — giữ dữ liệu gần nhất", msg)
        data = {**self.data, "stale": True}
        # Quan trắc cũng lỗi -> giữ nguyên 'current' cũ (không lùi về dự báo).
        if obs:
            self._set_current(data, now, obs)
        else:
            self._set_warning(data, now)  # qua nửa đêm: bỏ cảnh báo ngày cũ
        # Luôn tính lại: mốc mưa đã qua thì không còn "sắp" nữa.
        data["rain_soon"] = next_rain_point(data["hourly"], now, obs)
        return data

    def _check_health(self, data: dict) -> None:
        """Tạo/xoá repair issue: gọi OK nhưng thiếu dữ liệu lõi = API đổi schema."""
        issue_id = f"{ISSUE_NO_DATA}_{self.config_entry.entry_id}"
        healthy = (
            bool(data.get("daily"))
            or data.get("current", {}).get("temp") is not None
        )
        if healthy:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
        else:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                issue_id,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=ISSUE_NO_DATA,
                translation_placeholders={
                    "name": self.config_entry.title,
                    "coords": f"{self._lat}, {self._lon}",
                },
            )


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Chuyển entry bản cũ (v1, lưu CONF_URL scrape) sang v2 (lat/lon).

    Không suy ra được toạ độ từ URL tỉnh cũ -> dùng toạ độ nhà HA làm mặc định;
    người dùng dùng Reconfigure (bản đồ) để chỉnh đúng phường. Nhờ vậy sau khi
    cập nhật code, entry cũ TỰ nạp được thay vì crash (thiếu CONF_LAT).
    """
    if entry.version >= 2:
        return True

    lat = round(float(hass.config.latitude), 5)
    lon = round(float(hass.config.longitude), 5)
    hass.config_entries.async_update_entry(
        entry,
        data={CONF_LAT: lat, CONF_LON: lon, CONF_NAME: entry.title},
        unique_id=f"{lat},{lon}",
        version=2,
    )
    _LOGGER.warning(
        "Đã chuyển entry NCHMF '%s' sang toạ độ nhà HA (%s, %s) do đổi sang API "
        "theo lat/lon. Dùng Reconfigure (bản đồ) để chọn đúng phường.",
        entry.title,
        lat,
        lon,
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Nạp một config entry (một địa điểm)."""
    coordinator = NchmfCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Gỡ config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        hass.data[DOMAIN].pop(entry.entry_id, None)
    return unloaded


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload khi entry đổi (ví dụ đổi tên / toạ độ / scan interval)."""
    await hass.config_entries.async_reload(entry.entry_id)
