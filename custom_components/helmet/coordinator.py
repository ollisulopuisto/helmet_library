"""Keeps one library card's account up to date."""

from __future__ import annotations

import asyncio
import logging

from homeassistant.config_entries import ConfigEntry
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

    async def _async_update_data(self) -> Account:
        # Counted per card in hass.data, so that the count carries over the retries of setting the card up,
        # each of which makes a new coordinator.
        refusals: dict[str, int] = self.hass.data.setdefault(DOMAIN, {}).setdefault("login_refusals", {})
        entry_id = self.config_entry.entry_id
        # Until the read works, it is tried again sooner than hourly, but not so often as to load the library
        # while it is down.
        self.update_interval = RETRY_INTERVAL
        try:
            account = await self.client.account()
        except HelmetAuthError as err:
            refusals.pop(entry_id, None)
            raise ConfigEntryAuthFailed(f"The library didn't accept the card number and PIN: {err}") from err
        except HelmetLoginRefused as err:
            refusals[entry_id] = refusals.get(entry_id, 0) + 1
            if refusals[entry_id] >= REFUSALS_BEFORE_REAUTH:
                refusals.pop(entry_id)
                raise ConfigEntryAuthFailed(f"The library refused the login {REFUSALS_BEFORE_REAUTH} times") from err
            raise UpdateFailed(str(err)) from err
        except HelmetError as err:
            raise UpdateFailed(str(err)) from err
        refusals.pop(entry_id, None)
        self.update_interval = UPDATE_INTERVAL
        return account
