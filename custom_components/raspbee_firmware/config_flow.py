"""Config flow for RaspBee II Firmware."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
import voluptuous as vol

from .const import CONF_DEVICE_PATH, CONF_IEEE, CONF_INCLUDE_BETA, CONF_ZHA_ENTRY_ID, DOMAIN
from .zha_link import get_coordinator_info, raspbee_zha_entries, zha_device_path


class RaspBeeFirmwareConfigFlow(ConfigFlow, domain=DOMAIN):
    """Attach to the RaspBee II that ZHA uses."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Find the ZHA entry with a RaspBee II and confirm."""
        entries = raspbee_zha_entries(self.hass)
        if not entries:
            return self.async_abort(reason="no_raspbee")
        zha_entry = entries[0]
        path = zha_device_path(zha_entry)
        assert path is not None
        await self.async_set_unique_id(path)
        self._abort_if_unique_id_configured()

        if user_input is not None:
            data = {CONF_ZHA_ENTRY_ID: zha_entry.entry_id, CONF_DEVICE_PATH: path}
            if (info := get_coordinator_info(self.hass)) is not None:
                data[CONF_IEEE] = info.ieee
            return self.async_create_entry(title=f"RaspBee II ({path})", data=data)

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({}),
            description_placeholders={"path": path},
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow."""
        return RaspBeeFirmwareOptionsFlow()


class RaspBeeFirmwareOptionsFlow(OptionsFlow):
    """Choose whether betas are offered."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the options."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_INCLUDE_BETA,
                        default=self.config_entry.options.get(CONF_INCLUDE_BETA, False),
                    ): bool
                }
            ),
        )
