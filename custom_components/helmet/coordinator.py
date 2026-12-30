"""Keeps one library card's account up to date."""

from __future__ import annotations

import asyncio
import logging

from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import HelmetAuthError, HelmetClient, HelmetError, HelmetLoginRefused
from .const import DOMAIN, RETRY_INTERVAL, UPDATE_INTERVAL
from .parser import Account

_LOGGER = logging.getLogger(__name__)

type HelmetConfigEntry = ConfigEntry[HelmetCoordinator]

# A login the library refuses without saying why is tried again, and only this many in a row ask for the PIN.
# The library tells a wrong PIN in so many words, but should it ever not, the PIN isn't tried on and on,
# which could lock the card.
REFUSALS_BEFORE_REAUTH = 3
# The key of the refusal counts in hass.data[DOMAIN].
REFUSALS = "login_refusals"


class HelmetCoordinator(DataUpdateCoordinator[Account]):
    """Reads a card's loans, holds and fees once an hour."""

    config_entry: HelmetConfigEntry

    def __init__(self, hass: HomeAssistant, entry: HelmetConfigEntry, client: HelmetClient) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {entry.title}",
            update_interval=UPDATE_INTERVAL,
        )
        self.client = client
        # Held for the whole of a renewal, from choosing the loans to reading them again.
        self.renew_lock = asyncio.Lock()
        # Reads that failed one after another.
        self._failures = 0

    async def _async_update_data(self) -> Account:
        if any(self.config_entry.async_get_active_flows(self.hass, {SOURCE_REAUTH})):
            # The PIN was refused and Home Assistant is asking for it: trying it again, from a refresh, the
            # renew button or an automation, would only be another wrong attempt, which could lock the card.
            raise ConfigEntryAuthFailed("Waiting for the card's PIN to be given again")
        # Counted per card in hass.data, so that the count carries over the reloads of the card, each of which
        # makes a new coordinator.
        refusals: dict[str, int] = self.hass.data.setdefault(DOMAIN, {}).setdefault(REFUSALS, {})
        entry_id = self.config_entry.entry_id
        try:
            account = await self.client.account()
        except HelmetLoginRefused as err:
            refusals[entry_id] = refusals.get(entry_id, 0) + 1
            if refusals[entry_id] >= REFUSALS_BEFORE_REAUTH:
                refusals.pop(entry_id)
                raise ConfigEntryAuthFailed(f"The library refused the login {REFUSALS_BEFORE_REAUTH} times") from err
            self._retry_later()
            raise UpdateFailed(str(err)) from err
        except HelmetAuthError as err:
            refusals.pop(entry_id, None)
            raise ConfigEntryAuthFailed(f"The library didn't accept the card number and PIN: {err}") from err
        except HelmetError as err:
            # Only refusals one after another count: any other answer tells something else is the matter.
            refusals.pop(entry_id, None)
            self._retry_later()
            raise UpdateFailed(str(err)) from err
        refusals.pop(entry_id, None)
        self._failures = 0
        self.update_interval = UPDATE_INTERVAL
        return account

    def _retry_later(self) -> None:
        """Tries again sooner than hourly, and less often the longer the library stays down: 15, 30, 60 minutes."""
        self._failures += 1
        self.update_interval = min(RETRY_INTERVAL * 2 ** (self._failures - 1), UPDATE_INTERVAL)
