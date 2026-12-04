"""Fetches readings, keeps the login alive and imports long-term statistics."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, timedelta

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import StatisticData, StatisticMetaData
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    get_last_statistics,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfEnergy, UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    UNIT_ENERGY,
    UNIT_VOLUME,
    AsFynApiError,
    AsFynAuthError,
    AsFynClient,
    Product,
    Reading,
)
from .const import (
    BACKFILL_MONTHS,
    CONF_CLIENT_SECRET,
    CONF_CUSTOMER_ID,
    CONF_ESTATE,
    CONF_INSTALLATION,
    CONF_METER,
    CONF_REFRESH_TOKEN,
    DOMAIN,
    UPDATE_INTERVAL,
)

try:  # Home Assistant 2025.4+
    from homeassistant.components.recorder.models import StatisticMeanType
except ImportError:  # pragma: no cover
    StatisticMeanType = None  # type: ignore[assignment,misc]

_LOGGER = logging.getLogger(__name__)

type AsFynConfigEntry = ConfigEntry[AsFynCoordinator]

# unit used in the API -> (statistic suffix, display name, HA unit, unit class)
SERIES = {
    UNIT_ENERGY: ("heat_energy", "Heat energy", UnitOfEnergy.GIGA_JOULE, "energy"),
    UNIT_VOLUME: ("heat_water_volume", "Heating water volume", UnitOfVolume.CUBIC_METERS, "volume"),
}


WINDOW_DAYS = 30


@dataclass
class AsFynData:
    """Readings for display, per API unit.

    readings: the most recent month that has any (for latest-day / month totals).
    window: the last WINDOW_DAYS real days (for min / max / average).
    """

    readings: dict[str, list[Reading]] = field(default_factory=dict)
    window: dict[str, list[Reading]] = field(default_factory=dict)


def _month_start(day: date) -> date:
    return day.replace(day=1)


def _previous_month(day: date) -> date:
    return (day.replace(day=1) - timedelta(days=1)).replace(day=1)


def _next_month(day: date) -> date:
    return (day.replace(day=28) + timedelta(days=4)).replace(day=1)


def _trim_pending(readings: list[Reading]) -> list[Reading]:
    """Drop the API's zero-filled trailing days.

    The month endpoint returns every day of the month, filling days that have no
    measurement yet with a zero value. Those trailing zeros are not real
    readings: keeping them would show "0" as the latest reading (dated to the end
    of the month) and would lock pending days into the long-term statistics at
    zero before their real value arrives. A genuine zero day in the middle of the
    series is kept; it is only the run of zeros at the very end that is dropped.
    """
    trimmed = sorted(readings, key=lambda r: r.day)
    while trimmed and trimmed[-1].value == 0:
        trimmed.pop()
    return trimmed


class AsFynCoordinator(DataUpdateCoordinator[AsFynData]):
    """Polls the API and imports statistics."""

    config_entry: AsFynConfigEntry

    def __init__(self, hass: HomeAssistant, entry: AsFynConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=UPDATE_INTERVAL,
        )
        self.customer_id: str = entry.data[CONF_CUSTOMER_ID]
        self.estate: str = entry.data[CONF_ESTATE]
        self.installation: str = entry.data[CONF_INSTALLATION]
        self.product = Product(
            type="heat",
            name="",
            meter=entry.data[CONF_METER],
            installation=self.installation,
        )
        self.client = AsFynClient(
            async_get_clientsession(hass),
            refresh_token=entry.data[CONF_REFRESH_TOKEN],
            on_refresh_token=self._store_refresh_token,
            client_secret=entry.data.get(CONF_CLIENT_SECRET, ""),
        )

    def _store_refresh_token(self, token: str) -> None:
        """Persist a rotated refresh token before anything else can fail."""
        self.hass.config_entries.async_update_entry(
            self.config_entry,
            data={**self.config_entry.data, CONF_REFRESH_TOKEN: token},
        )

    def statistic_id(self, unit: str) -> str:
        return f"{DOMAIN}:{SERIES[unit][0]}_{self.installation}".lower()

    async def _async_update_data(self) -> AsFynData:
        today = dt_util.now().date()
        data = AsFynData()
        try:
            # Renew first, so the login stays alive even when no data is new.
            await self.client.refresh()
            for unit in SERIES:
                cache: dict[date, list[Reading]] = {}
                await self._import_statistics(unit, today, cache)
                current = _trim_pending(
                    await self._month(unit, _month_start(today), cache)
                )
                if not current:
                    current = _trim_pending(
                        await self._month(unit, _previous_month(today), cache)
                    )
                data.readings[unit] = current
                data.window[unit] = await self._recent_window(unit, today, cache)
        except AsFynAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except AsFynApiError as err:
            raise UpdateFailed(str(err)) from err
        return data

    async def _month(
        self, unit: str, month: date, cache: dict[date, list[Reading]]
    ) -> list[Reading]:
        if month not in cache:
            cache[month] = await self.client.get_month(
                self.customer_id,
                self.estate,
                self.product,
                unit,
                month.year,
                month.month,
            )
        return cache[month]

    async def _recent_window(
        self, unit: str, today: date, cache: dict[date, list[Reading]]
    ) -> list[Reading]:
        """The last WINDOW_DAYS real days, for min / max / average.

        Walks back month by month (reusing the import's cache) until it has
        enough days or the data runs out. Pending zero days are trimmed.
        """
        window: list[Reading] = []
        month = _month_start(today)
        for _ in range(4):  # at most a few months back to gather the window
            window = _trim_pending(await self._month(unit, month, cache)) + window
            if len(window) >= WINDOW_DAYS:
                break
            month = _previous_month(month)
        return window[-WINDOW_DAYS:]

    async def _import_statistics(
        self, unit: str, today: date, cache: dict[date, list[Reading]]
    ) -> None:
        """Add daily readings not yet in the recorder, dated to their own day."""
        stat_id = self.statistic_id(unit)
        last = await get_instance(self.hass).async_add_executor_job(
            get_last_statistics, self.hass, 1, stat_id, True, {"sum"}
        )

        readings: list[Reading] = []
        if last.get(stat_id):
            row = last[stat_id][0]
            last_sum = float(row.get("sum") or 0.0)
            start = row["start"]
            last_start = (
                dt_util.utc_from_timestamp(start)
                if isinstance(start, (int, float))
                else start
            )
            first_new = dt_util.as_local(last_start).date() + timedelta(days=1)
            month = _month_start(first_new)
            while month <= today:
                readings.extend(await self._month(unit, month, cache))
                month = _next_month(month)
            readings = [r for r in readings if r.day >= first_new]
        else:
            # First run: walk back until the months run out of data.
            last_sum = 0.0
            month = _month_start(today)
            seen_data = False
            for _ in range(BACKFILL_MONTHS):
                month_readings = await self._month(unit, month, cache)
                if month_readings:
                    seen_data = True
                    readings = month_readings + readings
                elif seen_data:
                    break
                month = _previous_month(month)

        complete: list[Reading] = []
        for reading in sorted(readings, key=lambda r: r.day):
            if reading.day >= today:
                break  # the current day is never complete
            if reading.estimated:
                break  # wait for the real reading instead of storing a guess
            complete.append(reading)

        stats: list[StatisticData] = []
        total = last_sum
        # Trim trailing zeros so pending days (zero-filled by the API) are not
        # stored at zero; they import once their real value arrives.
        for reading in _trim_pending(complete):
            total += reading.value
            stats.append(
                StatisticData(
                    start=dt_util.start_of_local_day(reading.day),
                    state=reading.value,
                    sum=total,
                )
            )
        if not stats:
            return

        suffix, name, ha_unit, unit_class = SERIES[unit]
        metadata = StatisticMetaData(
            has_sum=True,
            name=f"{name} {self.installation}",
            source=DOMAIN,
            statistic_id=stat_id,
            unit_of_measurement=ha_unit,
        )
        if StatisticMeanType is not None:
            metadata["mean_type"] = StatisticMeanType.NONE
        else:  # pragma: no cover
            metadata["has_mean"] = False
        metadata["unit_class"] = unit_class  # type: ignore[typeddict-unknown-key]

        _LOGGER.debug("Importing %s days into %s", len(stats), stat_id)
        async_add_external_statistics(self.hass, metadata, stats)
