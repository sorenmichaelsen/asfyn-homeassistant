"""Config flow: log in with MitID (or paste a refresh token), pick an address."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    AsFynApiError,
    AsFynAuthError,
    AsFynClient,
    AsFynClientRejected,
    AsFynLoginError,
    AsFynWebsiteLogin,
    Estate,
    LoginRequest,
    Product,
    new_login_request,
    parse_login_result,
    split_pasted_login,
)
from .const import (
    CONF_CLIENT_SECRET,
    CONF_CUSTOMER_ID,
    CONF_ESTATE,
    CONF_INSTALLATION,
    CONF_LOGIN_RESULT,
    CONF_METER,
    CONF_REFRESH_TOKEN,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)

_SECRET = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
_URL = TextSelector(TextSelectorConfig(type=TextSelectorType.URL))


class AsFynConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle setup and re-authentication."""

    VERSION = 1

    def __init__(self) -> None:
        self._client: AsFynClient | None = None
        self._login: LoginRequest | None = None
        self._customer_id = ""
        self._client_secret = ""
        self._estates: list[Estate] = []

    # --- helpers -------------------------------------------------------------

    def _new_client(self, refresh_token: str = "") -> AsFynClient:
        return AsFynClient(
            async_get_clientsession(self.hass),
            refresh_token,
            client_secret=self._client_secret,
        )

    def _login_request(self) -> LoginRequest:
        if self._login is None:
            self._login = new_login_request()
        return self._login

    async def _async_mitid_login(self, pasted: str) -> AsFynClient:
        """Turn the pasted asfyn.dk address into a logged-in client."""
        login = self._login_request()
        code = parse_login_result(pasted, login.state)
        client = self._new_client()
        try:
            await client.login_with_code(code, login.code_verifier)
        finally:
            # A code works once; the next attempt gets a fresh link.
            self._login = None
        return client

    @staticmethod
    def _error_key(err: Exception) -> str:
        if isinstance(err, AsFynWebsiteLogin):
            return "website_login"
        if isinstance(err, AsFynLoginError):
            return "bad_login_result"
        if isinstance(err, AsFynClientRejected):
            return "client_rejected"
        if isinstance(err, AsFynAuthError):
            return "invalid_auth"
        _LOGGER.exception("Could not reach asfyn.dk", exc_info=err)
        return "cannot_connect"

    # --- setup ---------------------------------------------------------------

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self.async_show_menu(step_id="user", menu_options=["token", "mitid"])

    async def async_step_mitid(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            self._customer_id = user_input[CONF_CUSTOMER_ID].strip()
            try:
                self._client = await self._async_mitid_login(
                    user_input[CONF_LOGIN_RESULT]
                )
                return await self._async_after_login()
            except (AsFynLoginError, AsFynAuthError, AsFynApiError) as err:
                errors["base"] = self._error_key(err)

        return self.async_show_form(
            step_id="mitid",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
                    {
                        vol.Required(CONF_LOGIN_RESULT): _URL,
                        vol.Required(CONF_CUSTOMER_ID): str,
                    }
                ),
                {CONF_CUSTOMER_ID: self._customer_id},
            ),
            description_placeholders={"login_url": self._login_request().url},
            errors=errors,
        )

    async def async_step_token(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        typed_customer = ""
        if user_input is not None:
            customer_from_paste, token = split_pasted_login(
                user_input[CONF_REFRESH_TOKEN]
            )
            typed_customer = (user_input.get(CONF_CUSTOMER_ID) or "").strip()
            self._customer_id = customer_from_paste or typed_customer
            if not token:
                errors["base"] = "bad_token"
            elif not self._customer_id:
                errors["base"] = "need_customer"
            else:
                self._client = self._new_client(token)
                try:
                    await self._client.refresh()
                    return await self._async_after_login()
                except (AsFynAuthError, AsFynApiError) as err:
                    errors["base"] = self._error_key(err)

        return self.async_show_form(
            step_id="token",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
                    {
                        vol.Required(CONF_REFRESH_TOKEN): _SECRET,
                        vol.Optional(CONF_CUSTOMER_ID): str,
                    }
                ),
                {CONF_CUSTOMER_ID: typed_customer},
            ),
            errors=errors,
        )

    async def _async_after_login(self) -> ConfigFlowResult:
        """Logged in: find the customer's addresses."""
        assert self._client is not None
        self._estates = await self._client.get_estates(self._customer_id)
        if not self._estates:
            return self.async_abort(reason="no_estates")
        if len(self._estates) == 1:
            return await self._async_finish(self._estates[0].id)
        return await self.async_step_estate()

    async def async_step_estate(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return await self._async_finish(user_input[CONF_ESTATE])

        default = next((e.id for e in self._estates if e.primary), self._estates[0].id)
        options = [SelectOptionDict(value=e.id, label=e.address) for e in self._estates]
        return self.async_show_form(
            step_id="estate",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ESTATE, default=default): SelectSelector(
                        SelectSelectorConfig(options=options)
                    )
                }
            ),
        )

    async def _async_finish(self, estate_id: str) -> ConfigFlowResult:
        assert self._client is not None
        try:
            products = await self._client.get_products(self._customer_id, estate_id)
        except AsFynAuthError:
            return self.async_abort(reason="invalid_auth")
        except AsFynApiError:
            return self.async_abort(reason="cannot_connect")

        heat: Product | None = next((p for p in products if p.type == "heat"), None)
        if heat is None:
            return self.async_abort(reason="no_heat_meter")

        await self.async_set_unique_id(f"{self._customer_id}_{heat.installation}")
        self._abort_if_unique_id_configured()

        address = next(
            (e.address for e in self._estates if e.id == estate_id), estate_id
        )
        data = {
            # Store the newest token: the one used to log in is already spent.
            CONF_REFRESH_TOKEN: self._client.refresh_token,
            CONF_CUSTOMER_ID: self._customer_id,
            CONF_ESTATE: estate_id,
            CONF_METER: heat.meter,
            CONF_INSTALLATION: heat.installation,
        }
        if self._client_secret:
            data[CONF_CLIENT_SECRET] = self._client_secret
        return self.async_create_entry(title=address, data=data)

    # --- re-authentication ---------------------------------------------------

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        self._client_secret = entry_data.get(CONF_CLIENT_SECRET, "")
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            pasted = (user_input.get(CONF_LOGIN_RESULT) or "").strip()
            _, token = split_pasted_login(user_input.get(CONF_REFRESH_TOKEN) or "")
            try:
                if pasted:
                    client = await self._async_mitid_login(pasted)
                elif token:
                    client = self._new_client(token)
                    await client.refresh()
                else:
                    raise AsFynLoginError("nothing pasted")
                await client.get_products(
                    entry.data[CONF_CUSTOMER_ID], entry.data[CONF_ESTATE]
                )
            except (AsFynLoginError, AsFynAuthError, AsFynApiError) as err:
                errors["base"] = self._error_key(err)
            else:
                return self.async_update_reload_and_abort(
                    entry,
                    data_updates={CONF_REFRESH_TOKEN: client.refresh_token},
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Optional(CONF_LOGIN_RESULT): _URL,
                    vol.Optional(CONF_REFRESH_TOKEN): _SECRET,
                }
            ),
            description_placeholders={"login_url": self._login_request().url},
            errors=errors,
        )
