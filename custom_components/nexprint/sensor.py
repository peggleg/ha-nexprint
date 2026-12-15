"""Sensor platform for Nexprint."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from homeassistant.components.sensor import (
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import NexprintConfigEntry
from .api import NexprintAccountData
from .const import BASE_URL, DOMAIN
from .coordinator import NexprintCoordinator


@dataclass(frozen=True, kw_only=True)
class NexprintSensorDescription(SensorEntityDescription):
    """Describes a Nexprint account sensor."""

    value_fn: Callable[[NexprintAccountData], Any]
    attr_fn: Callable[[NexprintAccountData], dict[str, Any]] | None = None


def _format_timestamp(value: int | None) -> str | None:
    """Return an ISO 8601 UTC timestamp from epoch milliseconds."""
    if not value:
        return None
    return datetime.fromtimestamp(value / 1000, tz=timezone.utc).isoformat()


def _format_voucher(voucher: dict[str, Any]) -> dict[str, Any]:
    """Return a voucher dict with an ISO expiry timestamp."""
    return {**voucher, "expires_at": _format_timestamp(voucher.get("expires_at"))}


SENSORS: tuple[NexprintSensorDescription, ...] = (
    NexprintSensorDescription(
        key="profile",
        name="Profile",
        icon="mdi:account-circle",
        value_fn=lambda d: d.nickname,
        attr_fn=lambda d: {
            "user_id": d.user_id,
            "email": d.email,
            "country": d.country_name,
            "printers": d.printers,
            "avatar_url": d.avatar_url,
        },
    ),
    NexprintSensorDescription(
        key="unread_messages",
        name="Unread messages",
        icon="mdi:bell-badge-outline",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: d.unread_messages_total,
        attr_fn=lambda d: {
            "system": d.unread_system,
            "comments": d.unread_comments,
            "following": d.unread_following,
            "activity": d.unread_activity,
            "models": d.unread_models,
        },
    ),
    NexprintSensorDescription(
        key="published_models",
        name="Published models",
        icon="mdi:cube-outline",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: d.published_models,
    ),
    NexprintSensorDescription(
        key="followers",
        name="Followers",
        icon="mdi:account-group",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: d.followers,
        attr_fn=lambda d: {
            "following": d.following,
        },
    ),
    NexprintSensorDescription(
        key="total_likes",
        name="Total likes",
        icon="mdi:heart",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: d.total_likes,
        attr_fn=lambda d: {
            "favorites": d.total_favorites,
        },
    ),
    NexprintSensorDescription(
        key="total_downloads",
        name="Total downloads",
        icon="mdi:download",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: d.total_downloads,
        attr_fn=lambda d: {
            "prints": d.total_prints,
        },
    ),
    NexprintSensorDescription(
        key="creator_points",
        name="Creator points",
        icon="mdi:star-circle",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: d.points_balance,
        attr_fn=lambda d: {
            "available_points": d.available_points,
            "frozen_points": d.frozen_points,
            "frozen_unlocks_at": _format_timestamp(d.frozen_unlocks_at),
            "expiring_this_month": d.expiring_points,
        },
    ),
    NexprintSensorDescription(
        key="available_points",
        name="Available points",
        icon="mdi:star",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: d.available_points,
    ),
    NexprintSensorDescription(
        key="frozen_points",
        name="Frozen points",
        icon="mdi:snowflake",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: d.frozen_points,
        attr_fn=lambda d: {
            "frozen_unlocks_at": _format_timestamp(d.frozen_unlocks_at),
            "next_unlock_at": _format_timestamp(d.next_unlock_at),
            "unlock_schedule": d.unlock_schedule,
        },
    ),
    NexprintSensorDescription(
        key="chests_available",
        name="Chests available",
        icon="mdi:treasure-chest",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: d.chests_available,
    ),
    NexprintSensorDescription(
        key="available_for_withdrawal",
        name="Available for withdrawal",
        icon="mdi:cash",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="USD",
        suggested_display_precision=2,
        value_fn=lambda d: d.wallet_available,
        attr_fn=lambda d: {
            "total_earned": d.wallet_total_earned,
            "withdraw_amount": d.wallet_withdrawn,
            "pending_withdraw_amount": d.wallet_pending_withdrawal,
            "withdraw_count": d.wallet_withdraw_count,
        },
    ),
    NexprintSensorDescription(
        key="vouchers_available",
        name="Vouchers available",
        icon="mdi:ticket-percent-outline",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: d.vouchers_available,
        attr_fn=lambda d: {
            "vouchers": [
                _format_voucher(voucher) for voucher in d.available_vouchers
            ],
            "used": d.vouchers_used,
        },
    ),
    NexprintSensorDescription(
        key="best_voucher_boost",
        name="Best voucher boost",
        icon="mdi:rocket-launch-outline",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: d.best_voucher["factor"] if d.best_voucher else 0.0,
        attr_fn=lambda d: _format_voucher(d.best_voucher) if d.best_voucher else {},
    ),
    NexprintSensorDescription(
        key="models_in_review",
        name="Models in review",
        icon="mdi:file-search-outline",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: d.models_in_review,
        attr_fn=lambda d: {"models": d.review_models},
    ),
    NexprintSensorDescription(
        key="models_failed",
        name="Failed models",
        icon="mdi:alert-circle-outline",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: d.models_failed,
        attr_fn=lambda d: {"models": d.failed_models},
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NexprintConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Nexprint sensor entities."""
    coordinator = entry.runtime_data
    async_add_entities(
        NexprintSensor(coordinator, entry, description) for description in SENSORS
    )


class NexprintSensor(CoordinatorEntity[NexprintCoordinator], SensorEntity):
    """Sensor representing a Nexprint user profile or notification metric."""

    _attr_has_entity_name = True
    entity_description: NexprintSensorDescription

    def __init__(
        self,
        coordinator: NexprintCoordinator,
        entry: NexprintConfigEntry,
        description: NexprintSensorDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        account = coordinator.data
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"user_{account.user_id}")},
            name=f"Nexprint ({account.nickname})",
            manufacturer="Elegoo",
            model="Nexprint Account",
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=f"{BASE_URL}/en/user/{account.user_id}",
        )

    @property
    def native_value(self) -> Any:
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.entity_description.attr_fn:
            return self.entity_description.attr_fn(self.coordinator.data)
        return None
