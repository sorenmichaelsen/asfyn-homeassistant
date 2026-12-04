"""End-to-end tests of the integration against a fake asfyn.dk API."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from freezegun.api import FrozenDateTimeFactory

from homeassistant import config_entries
from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.util import dt as dt_util

from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.asfyn.const import (
    CONF_CLIENT_SECRET,
    CONF_LOGIN_RESULT,
    CONF_CUSTOMER_ID,
    CONF_ESTATE,
    CONF_INSTALLATION,
    CONF_METER,
    CONF_REFRESH_TOKEN,
    DOMAIN,
    UPDATE_INTERVAL,
)

from .conftest import CUSTOMER, ESTATE, INSTALLATION, METER, FakeAsFyn

NOV = [round(0.12 + (i % 5) / 100, 2) for i in range(30)]  # 30 days
DEC = [0.20, 0.21, 0.22]  # 1-3 Dec; 3 Dec is "today" and must be skipped


@pytest.fixture
async def setup_tz(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    await hass.config.async_set_time_zone("Europe/Copenhagen")
    freezer.move_to(datetime(2026, 12, 3, 12, 0, tzinfo=dt_util.get_time_zone("Europe/Copenhagen")))


def _entry(token: str = "rt-0") -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="Testvej 1, 5000 Odense C",
        unique_id=f"{CUSTOMER}_{INSTALLATION}",
        data={
            CONF_REFRESH_TOKEN: token,
            CONF_CUSTOMER_ID: CUSTOMER,
            CONF_ESTATE: ESTATE,
            CONF_METER: METER,
            CONF_INSTALLATION: INSTALLATION,
        },
    )


def _fill(fake: FakeAsFyn) -> None:
    for unit, scale in (("gj", 1), ("m3", 7)):
        fake.add_days(unit, date(2026, 11, 1), [v * scale for v in NOV])
        fake.add_days(unit, date(2026, 12, 1), [v * scale for v in DEC])


async def _stats(hass: HomeAssistant, stat_id: str) -> list[dict]:
    await async_wait_recording_done(hass)
    from homeassistant.components.recorder import get_instance

    result = await get_instance(hass).async_add_executor_job(
        statistics_during_period,
        hass,
        dt_util.utc_from_timestamp(0),
        None,
        {stat_id},
        "hour",
        None,
        {"state", "sum"},
    )
    return result.get(stat_id, [])


# --- config flow -----------------------------------------------------------


async def _start(hass: HomeAssistant, option: str):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == ["token", "mitid"]
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": option}
    )


def _browser_login(fake: FakeAsFyn, login_url: str, code: str = "code-1") -> str:
    """Pretend the user logs in with MitID; return the address they land on."""
    parts = urlsplit(login_url)
    assert parts.netloc == "accounts.forsyningslogin.dk"
    assert parts.path == "/connect/authorize"
    q = {k: v[0] for k, v in parse_qs(parts.query).items()}
    assert q["client_id"] == "af-spa"
    assert q["response_type"] == "code"
    assert q["code_challenge_method"] == "S256"
    assert "offline_access" in q["scope"].split()
    fake.codes[code] = q["code_challenge"]
    return f"{q['redirect_uri']}?code={code}&scope=openid%20profile&state={q['state']}&session_state=xyz"


async def test_mitid_flow_creates_entry(
    hass: HomeAssistant, fake_api: FakeAsFyn, setup_tz
) -> None:
    _fill(fake_api)
    result = await _start(hass, "mitid")
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "mitid"
    landed = _browser_login(fake_api, result["description_placeholders"]["login_url"])

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_LOGIN_RESULT: f"  {landed} ", CONF_CUSTOMER_ID: CUSTOMER},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY, result
    assert result["data"][CONF_INSTALLATION] == INSTALLATION
    assert CONF_CLIENT_SECRET not in result["data"]
    await hass.async_block_till_done()
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert entry.state is ConfigEntryState.LOADED
    assert entry.data[CONF_REFRESH_TOKEN] in fake_api.valid_refresh


async def test_mitid_flow_rejects_wrong_or_reused_address(
    hass: HomeAssistant, fake_api: FakeAsFyn, setup_tz
) -> None:
    _fill(fake_api)
    result = await _start(hass, "mitid")
    url1 = result["description_placeholders"]["login_url"]
    landed = _browser_login(fake_api, url1)

    # Not an address with a code.
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_LOGIN_RESULT: "https://www.asfyn.dk/", CONF_CUSTOMER_ID: CUSTOMER}
    )
    assert result["errors"] == {"base": "bad_login_result"}
    # Same link is still offered: nothing was spent.
    assert result["description_placeholders"]["login_url"] == url1
    # Address from another login attempt (wrong state).
    assert "state=ha-" in landed
    other = landed.replace("state=ha-", "state=ha-x")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_LOGIN_RESULT: other, CONF_CUSTOMER_ID: CUSTOMER}
    )
    assert result["errors"] == {"base": "bad_login_result"}
    # The second address the asfyn.dk website moves on to after our login:
    # its own code and its own state (32 lowercase hex characters).
    website = (
        "https://www.asfyn.dk/select-customer/?code=0123456789ABCDEF0123456789ABCDEF"
        "&scope=openid%20profile%20customer%20offline_access"
        "&state=0f1e2d3c4b5a69788796a5b4c3d2e1f0&session_state=abc.DEF&view=select"
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_LOGIN_RESULT: website, CONF_CUSTOMER_ID: CUSTOMER}
    )
    assert result["errors"] == {"base": "website_login"}
    # Still the same link: the user can go back to the history right away.
    assert result["description_placeholders"]["login_url"] == url1
    # Login server said no (e.g. user cancelled MitID).
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_LOGIN_RESULT: "https://www.asfyn.dk/select-customer/?error=access_denied&state=s", CONF_CUSTOMER_ID: CUSTOMER},
    )
    assert result["errors"] == {"base": "bad_login_result"}

    # Code already redeemed (e.g. by the asfyn page) -> invalid_auth, new link.
    fake_api.codes.clear()
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_LOGIN_RESULT: landed, CONF_CUSTOMER_ID: CUSTOMER}
    )
    assert result["errors"] == {"base": "invalid_auth"}
    url2 = result["description_placeholders"]["login_url"]
    assert url2 != url1

    # Second try with the fresh link works.
    landed2 = _browser_login(fake_api, url2, code="code-2")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_LOGIN_RESULT: landed2, CONF_CUSTOMER_ID: CUSTOMER}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_paste_blob_fills_customer(
    hass: HomeAssistant, fake_api: FakeAsFyn, setup_tz
) -> None:
    """The bookmark copies "<customer>|<token>"; no customer field needed."""
    _fill(fake_api)
    result = await _start(hass, "token")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_REFRESH_TOKEN: f"{CUSTOMER}|rt-0"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY, result
    assert result["data"][CONF_CUSTOMER_ID] == CUSTOMER
    assert result["data"][CONF_INSTALLATION] == INSTALLATION
    assert CONF_CLIENT_SECRET not in result["data"]


async def test_paste_token_only_needs_customer(
    hass: HomeAssistant, fake_api: FakeAsFyn, setup_tz
) -> None:
    _fill(fake_api)
    result = await _start(hass, "token")
    # Just a token, no customer anywhere.
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_REFRESH_TOKEN: "rt-0"}
    )
    assert result["errors"] == {"base": "need_customer"}
    # Nothing pasted at all.
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_REFRESH_TOKEN: "   "}
    )
    assert result["errors"] == {"base": "bad_token"}
    # Typing the number in the box works.
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_REFRESH_TOKEN: "rt-0", CONF_CUSTOMER_ID: CUSTOMER}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_bundled_secret_is_sent(
    hass: HomeAssistant, fake_api: FakeAsFyn, setup_tz
) -> None:
    """Setup works without the user entering a secret (it is bundled)."""
    _fill(fake_api)
    result = await _start(hass, "token")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_REFRESH_TOKEN: f"{CUSTOMER}|rt-0"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY

    # If the server ever wants a different secret, that surfaces as client_rejected.
    fake_api.require_secret = "something-else"
    result2 = await _start(hass, "token")
    result2 = await hass.config_entries.flow.async_configure(
        result2["flow_id"], {CONF_REFRESH_TOKEN: "rt-0", CONF_CUSTOMER_ID: "99999999"}
    )
    assert result2["errors"] == {"base": "client_rejected"}


async def test_user_flow_creates_entry(
    hass: HomeAssistant, fake_api: FakeAsFyn, setup_tz
) -> None:
    _fill(fake_api)
    result = await _start(hass, "token")
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_REFRESH_TOKEN: '  "Bearer rt-0" ', CONF_CUSTOMER_ID: CUSTOMER},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY, result
    assert result["title"] == "Testvej 1, 5000 Odense C"
    data = result["data"]
    assert data[CONF_METER] == METER
    assert data[CONF_INSTALLATION] == INSTALLATION
    assert data[CONF_ESTATE] == ESTATE
    # The pasted token was spent during validation; the rotated one is stored
    # (and then rotated again when the entry starts, checked below).
    assert data[CONF_REFRESH_TOKEN] == "rt-1"
    await hass.async_block_till_done()
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert entry.state is ConfigEntryState.LOADED
    assert entry.data[CONF_REFRESH_TOKEN] in fake_api.valid_refresh


async def test_user_flow_bad_token(
    hass: HomeAssistant, fake_api: FakeAsFyn
) -> None:
    result = await _start(hass, "token")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_REFRESH_TOKEN: "wrong", CONF_CUSTOMER_ID: CUSTOMER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}


# --- polling, statistics, sensors -------------------------------------------


async def test_setup_imports_statistics_and_sensors(
    hass: HomeAssistant,
    fake_api: FakeAsFyn,
    setup_tz,
    freezer: FrozenDateTimeFactory,
) -> None:
    _fill(fake_api)
    entry = _entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED

    # Rotated token persisted.
    assert entry.data[CONF_REFRESH_TOKEN] in fake_api.valid_refresh
    assert entry.data[CONF_REFRESH_TOKEN] != "rt-0"

    stats = await _stats(hass, f"asfyn:heat_energy_{INSTALLATION}")
    # 30 Nov days + 1-2 Dec; 3 Dec ("today") left out.
    assert len(stats) == 32
    first = dt_util.as_local(dt_util.utc_from_timestamp(stats[0]["start"]))
    assert first == datetime(2026, 11, 1, tzinfo=first.tzinfo)
    assert stats[-1]["sum"] == pytest.approx(sum(NOV) + 0.20 + 0.21)
    vol = await _stats(hass, f"asfyn:heat_water_volume_{INSTALLATION}")
    assert vol[-1]["sum"] == pytest.approx(7 * (sum(NOV) + 0.20 + 0.21))

    state = hass.states.get("sensor.district_heating_testvej_1_5000_odense_c_heat_energy_this_month")
    assert state is not None, [s.entity_id for s in hass.states.async_all()]
    assert float(state.state) == pytest.approx(0.63)
    latest = hass.states.get("sensor.district_heating_testvej_1_5000_odense_c_heat_energy_latest_day")
    assert float(latest.state) == pytest.approx(0.22)
    assert latest.attributes["date"] == "2026-12-03"
    reading = hass.states.get("sensor.district_heating_testvej_1_5000_odense_c_latest_reading")
    assert reading.state == "2026-12-03"
    assert hass.states.get("sensor.district_heating_testvej_1_5000_odense_c_heating_water_this_month").attributes["unit_of_measurement"] == "m³"

    # Next day: one more day arrives, an estimated one after it.
    fake_api.add_days("gj", date(2026, 12, 4), [0.23], estimated_from=0)
    fake_api.add_days("m3", date(2026, 12, 4), [1.61], estimated_from=0)
    calls_before = fake_api.token_calls
    freezer.move_to(datetime(2026, 12, 5, 6, 0, tzinfo=dt_util.get_time_zone("Europe/Copenhagen")))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert fake_api.token_calls > calls_before  # login renewed on each poll

    stats = await _stats(hass, f"asfyn:heat_energy_{INSTALLATION}")
    # 3 Dec added (now complete); 4 Dec is estimated so it waits.
    assert len(stats) == 33
    assert stats[-1]["sum"] == pytest.approx(sum(NOV) + 0.20 + 0.21 + 0.22)
    assert entry.state is ConfigEntryState.LOADED


async def test_pending_zero_days_are_trimmed(
    hass: HomeAssistant,
    fake_api: FakeAsFyn,
    setup_tz,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The month endpoint zero-fills days with no reading yet.

    Those trailing zeros must not become the "latest reading" (dated to the end
    of the month) and must not lock pending days into statistics at zero.
    """
    # Only 1 Dec has a real value; 2-31 Dec are zero-filled by the API.
    for unit, scale in (("gj", 1), ("m3", 7)):
        fake_api.add_days(unit, date(2026, 11, 1), [v * scale for v in NOV])
        fake_api.add_days(unit, date(2026, 12, 1), [0.18 * scale] + [0.0] * 30)
    freezer.move_to(
        datetime(2026, 12, 4, 9, 0, tzinfo=dt_util.get_time_zone("Europe/Copenhagen"))
    )

    entry = _entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    # Latest reading is 1 Dec (0.18), not 31 Dec (0.0).
    latest = hass.states.get(
        "sensor.district_heating_testvej_1_5000_odense_c_heat_energy_latest_day"
    )
    assert float(latest.state) == pytest.approx(0.18)
    assert latest.attributes["date"] == "2026-12-01"
    reading = hass.states.get(
        "sensor.district_heating_testvej_1_5000_odense_c_latest_reading"
    )
    assert reading.state == "2026-12-01"
    month = hass.states.get(
        "sensor.district_heating_testvej_1_5000_odense_c_heat_energy_this_month"
    )
    assert float(month.state) == pytest.approx(0.18)

    # Statistics stop at 1 Dec; the zero-filled pending days are not stored.
    stats = await _stats(hass, f"asfyn:heat_energy_{INSTALLATION}")
    assert len(stats) == 31  # 30 Nov + 1 Dec
    last = dt_util.as_local(dt_util.utc_from_timestamp(stats[-1]["start"]))
    assert last == datetime(2026, 12, 1, tzinfo=last.tzinfo)
    assert stats[-1]["sum"] == pytest.approx(sum(NOV) + 0.18)

    # Next day 2 Dec gets its real value: it now imports (self-heals).
    fake_api.months[("gj", 2026, 12)] = []
    fake_api.months[("m3", 2026, 12)] = []
    for unit, scale in (("gj", 1), ("m3", 7)):
        fake_api.add_days(unit, date(2026, 12, 1), [0.18 * scale, 0.16 * scale] + [0.0] * 29)
    freezer.move_to(
        datetime(2026, 12, 5, 9, 0, tzinfo=dt_util.get_time_zone("Europe/Copenhagen"))
    )
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    stats = await _stats(hass, f"asfyn:heat_energy_{INSTALLATION}")
    assert len(stats) == 32  # 2 Dec added
    assert stats[-1]["sum"] == pytest.approx(sum(NOV) + 0.18 + 0.16)


async def test_min_max_avg_over_window(
    hass: HomeAssistant,
    fake_api: FakeAsFyn,
    setup_tz,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Average/min/max sensors summarise the last 30 real days."""
    from homeassistant.helpers import entity_registry as er

    # 29 days at 0.10 and one at 0.40 -> min 0.10, max 0.40, avg 0.11.
    for unit, scale in (("gj", 1), ("m3", 7)):
        fake_api.add_days(unit, date(2026, 11, 1), [0.10 * scale] * 29 + [0.40 * scale])
    freezer.move_to(
        datetime(2026, 12, 1, 9, 0, tzinfo=dt_util.get_time_zone("Europe/Copenhagen"))
    )

    entry = _entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    reg = er.async_get(hass)

    def value(key: str) -> float:
        ent = reg.async_get_entity_id("sensor", DOMAIN, f"{INSTALLATION}_{key}")
        return float(hass.states.get(ent).state)

    assert value("energy_avg_30d") == pytest.approx(0.11, abs=1e-3)
    assert value("energy_min_30d") == pytest.approx(0.10, abs=1e-3)
    assert value("energy_max_30d") == pytest.approx(0.40, abs=1e-3)


async def test_expired_login_starts_reauth(
    hass: HomeAssistant,
    fake_api: FakeAsFyn,
    setup_tz,
    freezer: FrozenDateTimeFactory,
) -> None:
    _fill(fake_api)
    entry = _entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    fake_api.reject_all = True
    freezer.tick(UPDATE_INTERVAL + timedelta(minutes=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert len(flows) == 1
    assert flows[0]["context"]["source"] == config_entries.SOURCE_REAUTH

    # User logs in again with MitID and pastes the address.
    fake_api.reject_all = False
    result = await hass.config_entries.flow.async_configure(flows[0]["flow_id"])
    assert result["step_id"] == "reauth_confirm"
    landed = _browser_login(fake_api, result["description_placeholders"]["login_url"])
    result = await hass.config_entries.flow.async_configure(
        flows[0]["flow_id"], {CONF_LOGIN_RESULT: landed}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert entry.data[CONF_REFRESH_TOKEN] in fake_api.valid_refresh


async def test_bad_token_at_startup_starts_reauth(
    hass: HomeAssistant, fake_api: FakeAsFyn, setup_tz
) -> None:
    entry = _entry(token="spent")
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert flows and flows[0]["context"]["source"] == config_entries.SOURCE_REAUTH


async def test_reauth_with_token(
    hass: HomeAssistant, fake_api: FakeAsFyn, setup_tz
) -> None:
    _fill(fake_api)
    entry = _entry(token="spent")
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    flow = hass.config_entries.flow.async_progress_by_handler(DOMAIN)[0]
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], {})
    assert result["errors"] == {"base": "bad_login_result"}
    fake_api.valid_refresh.add("rt-fresh")
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {CONF_REFRESH_TOKEN: "rt-fresh"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
