"""Repairs cho NCHMF.

Issue 'no_data' (API OK nhưng thiếu dữ liệu lõi) là fixable: bấm Fix trong
Settings > Repairs sẽ mở lại flow Reconfigure của đúng entry đó (đổi
điểm/trạm) thay vì chỉ hiển thị thông báo suông.
"""
from __future__ import annotations

import voluptuous as vol

from homeassistant.components.repairs import ConfirmRepairFlow
from homeassistant.config_entries import SOURCE_RECONFIGURE
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResult

from .const import DOMAIN


class NchmfNoDataRepairFlow(ConfirmRepairFlow):
    """Xác nhận rồi mở flow Reconfigure của entry bị lỗi."""

    def __init__(self, data: dict[str, str]) -> None:
        super().__init__()
        self._entry_id = data["entry_id"]
        self._placeholders = {k: data.get(k, "") for k in ("name", "coords")}

    async def async_step_confirm(
        self, user_input: dict[str, str] | None = None
    ) -> FlowResult:
        if user_input is not None:
            await self.hass.config_entries.flow.async_init(
                DOMAIN,
                context={"source": SOURCE_RECONFIGURE, "entry_id": self._entry_id},
            )
            return self.async_create_entry(title="", data={})
        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema({}),
            description_placeholders=self._placeholders,
        )


async def async_create_fix_flow(
    hass: HomeAssistant, issue_id: str, data: dict[str, str] | None
) -> ConfirmRepairFlow:
    """HA gọi hàm này khi người dùng bấm Fix trên issue."""
    return NchmfNoDataRepairFlow(data or {})
