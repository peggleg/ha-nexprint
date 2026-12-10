"""DataUpdateCoordinator for Nexprint."""

from __future__ import annotations

from datetime import timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    NexprintAccountData,
    NexprintApiClient,
    NexprintApiError,
    NexprintAuthError,
)
from .const import (
    CONF_ACCESS_TOKEN,
    CONF_REFRESH_TOKEN,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL_MINUTES,
    DOMAIN,
    EVENT_MODEL_REVIEW_CHANGED,
)

_LOGGER = logging.getLogger(__name__)


class NexprintCoordinator(DataUpdateCoordinator[NexprintAccountData]):
    """Coordinator polling Nexprint account profile and message state."""

    config_entry: ConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: NexprintApiClient,
    ) -> None:
        self.client = client
        interval_minutes = entry.options.get(
            CONF_SCAN_INTERVAL,
            entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL_MINUTES),
        )
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_{entry.entry_id}",
            update_interval=timedelta(minutes=int(interval_minutes)),
        )

    async def _async_update_data(self) -> NexprintAccountData:
        """Fetch latest profile and notification state."""
        try:
            data = await self.client.async_get_account_data()
        except NexprintAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except NexprintApiError as err:
            raise UpdateFailed(str(err)) from err

        if self.data is not None:
            self._fire_review_event(self.data, data)

        if (
            self.client.access_token != self.config_entry.data.get(CONF_ACCESS_TOKEN)
            or self.client.refresh_token
            != self.config_entry.data.get(CONF_REFRESH_TOKEN)
        ):
            self.hass.config_entries.async_update_entry(
                self.config_entry,
                data={
                    **self.config_entry.data,
                    CONF_ACCESS_TOKEN: self.client.access_token or "",
                    CONF_REFRESH_TOKEN: self.client.refresh_token or "",
                },
            )

        return data

    def _fire_review_event(
        self, previous: NexprintAccountData, current: NexprintAccountData
    ) -> None:
        """Fire a bus event when a model leaves or fails review."""
        old_review = {m["model_id"]: m for m in previous.review_models}
        new_review = {m["model_id"]: m for m in current.review_models}
        old_failed = {m["model_id"]: m for m in previous.failed_models}
        new_failed = {m["model_id"]: m for m in current.failed_models}

        rejected = {
            model_id: model
            for model_id, model in new_failed.items()
            if model_id not in old_failed
        }
        # A resubmitted model keeps its examineMsg while back in review.
        rejected.update(
            {
                model_id: model
                for model_id, model in new_review.items()
                if model_id not in old_failed
                and model.get("reason")
                and (
                    model_id not in old_review
                    or not old_review[model_id].get("reason")
                )
            }
        )
        resubmitted = [
            model for model_id, model in new_review.items() if model_id in old_failed
        ]
        left_review = [
            model
            for model_id, model in old_review.items()
            if model_id not in new_review and model_id not in new_failed
        ]
        approved = (
            left_review if current.published_models > previous.published_models else []
        )

        if not (rejected or resubmitted or left_review):
            return

        if rejected:
            change = "rejected"
        elif approved:
            change = "approved"
        elif resubmitted:
            change = "resubmitted"
        else:
            change = "changed"

        self.hass.bus.async_fire(
            EVENT_MODEL_REVIEW_CHANGED,
            {
                "change": change,
                "approved": approved,
                "rejected": list(rejected.values()),
                "resubmitted": resubmitted,
                "left_review": left_review,
                "in_review": current.models_in_review,
                "failed": current.models_failed,
                "published": current.published_models,
                "previous_in_review": previous.models_in_review,
                "previous_failed": previous.models_failed,
                "previous_published": previous.published_models,
            },
        )
