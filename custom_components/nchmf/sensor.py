"""Sensor phụ trợ cho NCHMF: nhiệt độ, độ ẩm, gió, mưa, mây... (hiện tại)."""
from __future__ import annotations

from datetime import timedelta

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfPrecipitationDepth,
    UnitOfSpeed,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import ATTRIBUTION, DOMAIN, WARNING_NONE_SEVERITY, WARNING_NONE_TEXT
from .parser import daily_for


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = hass.data[DOMAIN][entry.entry_id]
    # Sensor "Xác suất mưa" đã bỏ ở 2.11.0 -> xoá khỏi registry của bản cài cũ.
    registry = er.async_get(hass)
    old_id = registry.async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_pop")
    if old_id:
        registry.async_remove(old_id)
    async_add_entities(
        [
            NchmfTemp(coordinator, entry),
            NchmfHumidity(coordinator, entry),
            NchmfWind(coordinator, entry),
            NchmfPrecip(coordinator, entry),
            NchmfCloud(coordinator, entry),
            NchmfWindDir(coordinator, entry),
            NchmfCondition(coordinator, entry),
            NchmfWarningText(coordinator, entry),
            NchmfWarningSeverity(coordinator, entry),
            NchmfObsStation(coordinator, entry),
            NchmfApparentTemp(coordinator, entry),
            NchmfTodayHigh(coordinator, entry),
            NchmfTodayLow(coordinator, entry),
            NchmfTomorrow(coordinator, entry),
        ]
    )


class _Base(CoordinatorEntity, SensorEntity):
    _attr_has_entity_name = True
    _attr_attribution = ATTRIBUTION

    def __init__(self, coordinator, entry: ConfigEntry, key: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, entry.entry_id)},
            "name": entry.title,
            "manufacturer": "Minh Phan",
            "model": "Vietnam Weather",
        }

    @property
    def _current(self) -> dict:
        return (self.coordinator.data or {}).get("current", {}) or {}

    def _daily(self, days_ahead: int) -> dict:
        """Bản ghi daily theo ngày: 0 = hôm nay, 1 = ngày mai."""
        daily = (self.coordinator.data or {}).get("daily") or []
        return daily_for(daily, dt_util.now().date() + timedelta(days=days_ahead))


# Nhiệt độ / độ ẩm / gió: KHÔNG đặt name -> HA lấy tên theo device_class (đã
# dịch sẵn en/vi). entity_id của bản đã cài giữ nguyên (nằm trong registry).
class NchmfTemp(_Base):
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS

    def __init__(self, coordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "temperature")

    @property
    def native_value(self):
        return self._current.get("temp")


class NchmfHumidity(_Base):
    _attr_device_class = SensorDeviceClass.HUMIDITY
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = PERCENTAGE

    def __init__(self, coordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "humidity")

    @property
    def native_value(self):
        return self._current.get("humidity")


class NchmfWind(_Base):
    _attr_device_class = SensorDeviceClass.WIND_SPEED
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfSpeed.METERS_PER_SECOND

    def __init__(self, coordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "wind_speed")

    @property
    def native_value(self):
        return self._current.get("wind_speed")

    @property
    def extra_state_attributes(self) -> dict:
        return {
            "wind_dir": self._current.get("wind_dir"),
            "wind_bearing": self._current.get("wind_bearing"),
        }


class NchmfPrecip(_Base):
    """Lượng mưa (mm) — quan trắc (Rainfall) nếu có, else forecast (Prec)."""

    _attr_device_class = SensorDeviceClass.PRECIPITATION
    # KHÔNG đặt state_class: đây là lượng mưa của một kỳ quan trắc/dự báo, không
    # phải bộ đếm cộng dồn -> TOTAL sẽ trừ vào tổng mỗi khi giá trị giảm.
    _attr_native_unit_of_measurement = UnitOfPrecipitationDepth.MILLIMETERS

    def __init__(self, coordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "precipitation")

    @property
    def native_value(self):
        return self._current.get("precipitation")


class NchmfCloud(_Base):
    """Lượng mây (%) — Cloud (0..1) quy đổi sang phần trăm."""

    _attr_translation_key = "cloud"
    _attr_icon = "mdi:weather-cloudy"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = PERCENTAGE

    def __init__(self, coordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "cloud")

    @property
    def native_value(self):
        c = self._current.get("cloud")
        if c is None:
            return None
        # Cloud thường là 0..1; nếu đã là % (>1) thì giữ nguyên.
        return round(c * 100) if c <= 1 else round(c)


class NchmfWindDir(_Base):
    """Hướng gió (nhãn tiếng Việt); độ ở attr wind_bearing."""

    _attr_translation_key = "wind_direction"
    _attr_icon = "mdi:compass-outline"

    def __init__(self, coordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "wind_direction")

    @property
    def native_value(self):
        return self._current.get("wind_dir") or None

    @property
    def extra_state_attributes(self) -> dict:
        return {"wind_bearing": self._current.get("wind_bearing")}


class NchmfCondition(_Base):
    """Điều kiện thời tiết (mô tả tiếng Việt của KTTV)."""

    _attr_translation_key = "condition"
    _attr_icon = "mdi:weather-partly-cloudy"

    def __init__(self, coordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "condition")

    @property
    def native_value(self):
        return self._current.get("condition_text") or None

    @property
    def extra_state_attributes(self) -> dict:
        return {
            "condition": self._current.get("condition"),  # mã HA
            "icon_url": self._current.get("icon"),  # icon KTTV thật
        }


class NchmfWarningText(_Base):
    """Nội dung đầy đủ cảnh báo thời tiết (Weather_War) — entity riêng để có
    lịch sử/logbook và dùng trực tiếp trong template automation, thay vì chỉ
    nằm trong extra_state_attributes của binary_sensor cảnh báo."""

    _attr_translation_key = "warning_text"
    _attr_icon = "mdi:alert-outline"

    def __init__(self, coordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "warning_text")

    @property
    def native_value(self):
        text = self._current.get("warning")
        if not text:
            return WARNING_NONE_TEXT
        # State entity của HA giới hạn 255 ký tự -> cắt bớt, giữ bản đầy đủ
        # trong attribute cho automation/notify cần toàn văn.
        return text if len(text) <= 255 else text[:252] + "..."

    @property
    def extra_state_attributes(self) -> dict:
        return {"warning_full": self._current.get("warning")}


class NchmfWarningSeverity(_Base):
    """Mức độ cảnh báo (severe/moderate/minor), suy ra từ nội dung Weather_War
    -> cho automation lọc theo mức độ nguy hiểm thay vì chỉ on/off chung."""

    _attr_translation_key = "warning_severity"
    _attr_icon = "mdi:alert-decagram-outline"

    def __init__(self, coordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "warning_severity")

    @property
    def native_value(self):
        return self._current.get("warning_severity") or WARNING_NONE_SEVERITY

    @property
    def extra_state_attributes(self) -> dict:
        return {"warning_type": self._current.get("warning_type")}


class NchmfApparentTemp(_Base):
    """Nhiệt độ cảm nhận ("feels like"): tính từ temp/humidity/wind hiện có,
    không cần field API mới — quan trọng ở VN vì nóng ẩm khiến cảm nhận khác
    hẳn nhiệt độ đo."""

    _attr_translation_key = "apparent_temperature"
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS

    def __init__(self, coordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "apparent_temperature")

    @property
    def native_value(self):
        return self._current.get("apparent_temp")


class NchmfTodayHigh(_Base):
    """Nhiệt độ cao nhất hôm nay (Tmax của bản ghi daily đầu tiên)."""

    _attr_translation_key = "today_high"
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS

    def __init__(self, coordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "today_high")

    @property
    def native_value(self):
        return self._daily(0).get("temperature")


class NchmfTodayLow(_Base):
    """Nhiệt độ thấp nhất hôm nay (Tmin của bản ghi daily đầu tiên)."""

    _attr_translation_key = "today_low"
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS

    def __init__(self, coordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "today_low")

    @property
    def native_value(self):
        return self._daily(0).get("templow")


class NchmfTomorrow(_Base):
    """Tóm tắt dự báo ngày mai (mô tả + Tmax/Tmin/mưa) — xem nhanh không cần
    mở forecast của weather entity."""

    _attr_translation_key = "tomorrow"
    _attr_icon = "mdi:calendar-arrow-right"

    def __init__(self, coordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "tomorrow")

    @property
    def native_value(self):
        return self._daily(1).get("condition_text") or None

    @property
    def extra_state_attributes(self) -> dict:
        d = self._daily(1)
        return {
            "date": d.get("datetime"),
            "condition": d.get("condition"),
            "temperature_high": d.get("temperature"),
            "temperature_low": d.get("templow"),
            "precipitation": d.get("precipitation"),
        }


class NchmfObsStation(_Base):
    """Trạm quan trắc gần nhất (nguồn 'hiện tại'). Sensor chẩn đoán."""

    _attr_translation_key = "observation_station"
    _attr_icon = "mdi:map-marker-radius-outline"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "observation_station")

    @property
    def native_value(self):
        return self._current.get("obs_station") or None

    @property
    def extra_state_attributes(self) -> dict:
        data = self.coordinator.data or {}
        return {
            "observation_time": self._current.get("obs_time"),
            "current_source": data.get("current_source"),
            # Phường thật của điểm quan trắc (StationName), khác tên trạm gần nhất.
            "observation_ward": self._current.get("obs_ward"),
        }
