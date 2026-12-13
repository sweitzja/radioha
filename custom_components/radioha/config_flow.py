"""Config flow for RadioHA: one instance, no options."""
from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult

from .const import DOMAIN


class RadioHAConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for RadioHA."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        if user_input is not None:
            return self.async_create_entry(title="RadioHA", data={})
        return self.async_show_form(step_id="user")

    async def async_step_import(self, import_data: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        return self.async_create_entry(title="RadioHA", data={})
