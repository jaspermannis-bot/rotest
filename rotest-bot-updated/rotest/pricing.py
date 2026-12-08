"""Paid / volunteer / VIP pricing and fee rules."""

from __future__ import annotations

from dataclasses import dataclass


class PricingError(ValueError):
    """Invalid tester count, payment, or fee combination."""


@dataclass(frozen=True)
class PriceConfig:
    min_testers: int = 5
    max_testers: int = 20
    min_payment: int = 100
    instant_fee: int = 500
    mod_list_fee: int = 500
    mod_list_enabled: bool = True
    type_fee: int = 0
    name: str = "Paid Test"


MAX_SELECT_OPTIONS = 25


def reward_choices(options: list[int], min_payment: int) -> list[int]:
    """Preset reward amounts at/above the minimum; leaves one select slot for 'Custom amount'."""
    return sorted({int(o) for o in options if int(o) >= min_payment})[: MAX_SELECT_OPTIONS - 1]


@dataclass(frozen=True)
class PaymentBreakdown:
    tester_count: int
    per_tester_payment: int
    tester_subtotal: int
    instant_fee: int
    mod_list_fee: int
    type_fee: int = 0
    total: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "tester_count": self.tester_count,
            "per_tester_payment": self.per_tester_payment,
            "tester_subtotal": self.tester_subtotal,
            "instant_fee": self.instant_fee,
            "mod_list_fee": self.mod_list_fee,
            "type_fee": self.type_fee,
            "total": self.total,
        }


def _require_int(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise PricingError(f"{field} must be an integer")
    return value


def validate_tester_count(count: object, cfg: PriceConfig | None = None) -> int:
    cfg = cfg or PriceConfig()
    count = _require_int(count, "Tester count")
    if count < cfg.min_testers or count > cfg.max_testers:
        raise PricingError(
            f"{cfg.name} tester count must be between {cfg.min_testers} and {cfg.max_testers} (got {count})"
        )
    return count


def validate_per_tester_payment(amount: object, cfg: PriceConfig | None = None) -> int:
    cfg = cfg or PriceConfig()
    amount = _require_int(amount, "Tester payment")
    if amount < cfg.min_payment:
        raise PricingError(
            f"{cfg.name} reward must be at least {cfg.min_payment} Robux per tester (got {amount})"
        )
    return amount


def volunteer_breakdown() -> PaymentBreakdown:
    """Volunteer Tests are always completely free. No fees may be added."""
    return PaymentBreakdown(
        tester_count=0,
        per_tester_payment=0,
        tester_subtotal=0,
        instant_fee=0,
        mod_list_fee=0,
        type_fee=0,
        total=0,
    )


def assert_volunteer_is_free(
    *,
    per_tester_payment: int = 0,
    instant: bool = False,
    mod_list: bool = False,
    extra_fees: int = 0,
) -> None:
    if per_tester_payment or instant or mod_list or extra_fees:
        raise PricingError("Volunteer Tests must always remain free")


def calculate_total(
    tester_count: int,
    per_tester_payment: int,
    *,
    instant: bool = False,
    mod_list: bool = False,
    cfg: PriceConfig | None = None,
    test_type: str = "paid",
) -> PaymentBreakdown:
    """Calculate the host's payable total.

    ``per_tester_payment`` is the Robux each tester earns (minimum from config).
    The host subtotal is ``tester_count * per_tester_payment``, plus optional fees.
    """
    cfg = cfg or PriceConfig()
    if test_type == "volunteer":
        assert_volunteer_is_free(
            per_tester_payment=per_tester_payment or 0,
            instant=instant,
            mod_list=mod_list,
        )
        return volunteer_breakdown()

    validate_tester_count(tester_count, cfg)
    validate_per_tester_payment(per_tester_payment, cfg)
    if mod_list and not cfg.mod_list_enabled:
        raise PricingError(
            "Moderator List Creation is available only when enabled for this test type"
        )
    instant_fee = cfg.instant_fee if instant else 0
    mod_fee = cfg.mod_list_fee if mod_list else 0
    type_fee = cfg.type_fee if test_type in {"vip", "private"} else 0
    subtotal = tester_count * per_tester_payment
    return PaymentBreakdown(
        tester_count=tester_count,
        per_tester_payment=per_tester_payment,
        tester_subtotal=subtotal,
        instant_fee=instant_fee,
        mod_list_fee=mod_fee,
        type_fee=type_fee,
        total=subtotal + instant_fee + mod_fee + type_fee,
    )
